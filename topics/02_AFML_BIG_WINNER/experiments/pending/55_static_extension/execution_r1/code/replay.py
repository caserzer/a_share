"""Replay six distinct stock subaccounts and join the seven EP53 static allocations per phase."""

from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
import json
from multiprocessing import get_context
from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
import pandas as pd

RUN = Path(__file__).resolve().parents[1]
EP54 = RUN.parents[1] / "54_dynamic_reserve_and_h5_attribution" / "execution_r1"
sys.path.insert(0, str(EP54 / "code"))
import merger_replay as merger
from extension_book import opening, continuous_audit
from env54 import A, B, rt, digest
from books53 import StaticStockBook
from shared53 import CFG, OUT as OLD
from diagnostics53 import compare_rows
from settle import frame
import funds52
from extension_collect import raw, table

OUT = RUN / "results"
BASES = ("R5_CASH", "R10_CASH", "R10_FULL")


def merged_gold(api):
    old = funds52.raw("518880.SH", api)
    new = table(raw(RUN / "inputs" / f"{api}_518880.SH.json.gz"))
    if api == "fund_div":
        return pd.concat([old, new]).drop_duplicates()
    key = ["ts_code", "trade_date"]
    overlap = old.merge(new, on=key, suffixes=("_old", "_new"))
    assert sorted(overlap.trade_date) == ["20261009", "20261012"]
    for col in ["open", "close", "vol"] if api == "fund_daily" else ["adj_factor"]:
        np.testing.assert_allclose(
            overlap[col + "_old"], overlap[col + "_new"], atol=1e-8, rtol=0
        )
    return pd.concat([old, new[~new.trade_date.isin(old.trade_date)]])


def defense(name, phase, stock):
    """The original passive holding has no subsequent orders. Carry cash and registered ETF rights."""
    ref = OLD / "books" / f"p{phase}" / name
    result = stock.copy()
    if name.endswith(("FULL", "CASH")):
        cash = 0 if name.endswith("FULL") else 1_000_000
        result[["cash", "nav"]] += cash
        return result, cash, pd.DataFrame()
    ledger = pd.read_parquet(ref / "treasury.parquet").set_index("i")
    positions = pd.read_parquet(ref / "treasury_positions.parquet")
    assert (
        ledger.to_fund_cents.eq(0).all() and ledger.loc[A + 1 :, "trades"].eq(0).all()
    )
    units = positions.loc[positions.i == B - 1].set_index("code").units.to_dict()
    assert ledger.at[B - 1, "fund_claims"] == 0
    cents = funds52.cents(ledger.at[B - 1, "reserve_cash"])
    claims = {}
    records = {
        (row.code, row.ex_date): row.record_units
        for row in pd.read_parquet(ref / "treasury_events.parquet")
        .query("event == 'record' and i < @B")
        .itertuples()
    }
    rows = []
    for i in range(B, END + 1):
        date = str(IDX[i].date())
        value = 0.0
        opening_value = 0.0
        for code, qty in units.items():
            market = MARKETS[code]
            for kind, symbol, ex, amount in market.events.get(date, []):
                assert code == symbol
                if kind == "record":
                    records[code, ex] = qty
                elif kind == "ex":
                    claims[code, ex] = funds52.cents(
                        Decimal(str(amount)) * int(records[code, ex])
                    )
                elif kind == "pay":
                    cents += claims.pop((code, ex))
            op, close, _ = market.quotes[code, date]
            opening_value += op * qty
            value += close * qty
        rows.append(
            dict(
                i=i,
                reserve_cash=cents / 100,
                fund_claims=sum(claims.values()) / 100,
                fund_value=value,
                fund_open_value=opening_value,
            )
        )
    tail = pd.DataFrame(rows).set_index("i")
    # The sealed terminal is the same opening ETF mark; it has no ETF event that day.
    assert all(not MARKETS[c].events.get(str(IDX[B].date())) for c in units)
    np.testing.assert_allclose(
        tail.at[B, "fund_open_value"], ledger.at[B, "fund_value"], atol=0.005, rtol=0
    )
    cols = ["reserve_cash", "fund_claims", "fund_value"]
    alloc = pd.concat([ledger.loc[: B - 1, cols], tail[cols]])
    assert result.i.tolist() == alloc.index.tolist()
    result["cash"] += alloc.reserve_cash.to_numpy()
    result["receivable"] += alloc.fund_claims.to_numpy()
    result["etf_value"] = alloc.fund_value.to_numpy()
    result["nav"] += alloc.sum(axis=1).to_numpy()
    for k, source, scale in [
        ("fee", "fee_cents", 100),
        ("min_triggers", "min_fees", 1),
        ("plan", "plan", 1),
        ("matched", "matched", 1),
        ("trades", "trades", 1),
    ]:
        result.loc[result.i < B, k] += ledger.loc[: B - 1, source].to_numpy() / scale
    open_nav = (
        tail.at[B, "fund_open_value"]
        + tail.at[B, "reserve_cash"]
        + tail.at[B, "fund_claims"]
    )
    return result, open_nav, tail.assign(**{f"units_{c}": q for c, q in units.items()})


def check_table(data, path, label, checks):
    finite = pd.read_parquet(path)
    through = PREFIX if label == "finite" else IDX.get_loc(pd.Timestamp("2026-10-08"))
    actual = data[data.i <= through]
    if label == "continuous":
        actual = actual[actual.i > PREFIX]
    expected = finite[finite.i <= through]
    if "tranche" in data:
        actual = actual.assign(tranche=actual.tranche.map(tuple))
        expected = expected.assign(tranche=expected.tranche.map(tuple))
    compare_rows(
        actual,
        expected,
        str(path),
        money=("plan", "matched", "cash_error")
        if path.stem in ("daily", "stock_daily")
        else (),
    )
    checks.append(
        dict(
            reference=label,
            table=path.stem,
            rows=len(actual),
            through=str(IDX[through].date()),
        )
    )


def replay(task):
    arm, phase = task
    book = StaticStockBook(CTX, CFG, arm, phase)
    book.b = len(IDX) - 1
    empty_reserve = SimpleNamespace(state=SimpleNamespace(unpaid=[], unassigned=0))
    for i in range(A, END + 1):
        if i == B:
            stock_open = opening(empty_reserve, book, i, IDX[i])
        book.step(i)
    schema = rt.engine.SCHEMA | rt.engine.EXTRA
    frames = {k: frame(book.log[k], schema[k]) for k in rt.TABLES}
    frames["corridor_tranches"] = frame(
        book.log["corridor_tranches"], "i p direction cents tranche"
    )
    stock = frames["stock_daily"] = frames["daily"]
    errors = continuous_audit(frames, book, END)
    assert all(np.isfinite(list(errors.values())))
    source = OLD / "books" / f"p{phase}" / arm
    checks = []
    dest = OUT / "stock" / f"p{phase}" / arm
    dest.mkdir(exist_ok=True, parents=True)
    for k, v in frames.items():
        if k == "daily":
            continue
        for label, loc in [
            ("finite", source),
            ("continuous", OLD / "continuous" / f"p{phase}" / arm),
        ]:
            check_table(v, loc / f"{k}.parquet", label, checks)
        v[v.i > PREFIX].to_parquet(
            dest / f"{k}.parquet", index=False, compression="zstd"
        )
    actions = frames["actions"]
    converted = actions[actions.i.eq(IDX.get_loc(pd.Timestamp("2026-10-29")))]
    expected = 0
    for old, receiver, bp in book.m.ep54_successions:
        qty = -int(
            converted.loc[
                (converted.kind == "conversion_out") & (converted.j == old), "value"
            ].sum()
        )
        expected += qty * bp // 10000
    received = converted.loc[converted.kind.eq("conversion_in"), "value"].sum()
    assert expected == received
    (dest / "audit.json").write_text(
        json.dumps(dict(errors=errors, merger_received=int(received)), indent=2)
    )
    pd.DataFrame(checks).to_csv(dest / "checks.csv", index=False)
    assets = ["FULL"] if arm.endswith("FULL") else ["CASH", "BOND", "MIX"]
    for asset in assets:
        name = arm.split("_")[0] + "_" + asset
        d, fund_open, treasury = defense(name, phase, stock)
        checks = []
        for label, folder in [("finite", "books"), ("continuous", "continuous")]:
            check_table(
                d, OLD / folder / f"p{phase}" / name / "daily.parquet", label, checks
            )
        np.testing.assert_allclose(
            d.nav,
            d.cash + d.receivable + d.stock_value + d.get("etf_value", 0),
            atol=0.005,
            rtol=0,
        )
        account = OUT / "books" / f"p{phase}" / name
        account.mkdir(exist_ok=True, parents=True)
        d.to_parquet(account / "daily.parquet", index=False, compression="zstd")
        if not treasury.empty:
            treasury.to_csv(account / "treasury.csv")
        pd.DataFrame(checks).to_csv(account / "checks.csv", index=False)
        finite = pd.read_parquet(
            OLD / "books" / f"p{phase}" / name / "daily.parquet"
        ).set_index("i")
        overlap = (
            d.set_index("i")
            .loc[PREFIX + 1 : B, ["date", "nav"]]
            .rename(columns={"nav": "extended_nav"})
        )
        overlap.loc[B, "extended_nav"] = stock_open + fund_open
        overlap["finite_nav"] = finite.loc[overlap.index, "nav"]
        overlap["mark"] = np.where(overlap.index == B, "open", "close")
        overlap["gap_cny"] = overlap.extended_nav - overlap.finite_nav
        overlap.to_csv(account / "overlap.csv")
    print(arm, phase, "reconciled", flush=True)


if __name__ == "__main__":
    subprocess.run(
        ["sha256sum", "--quiet", "--check", "execution_r1/inputs.sha256"],
        cwd=RUN.parent,
        check=True,
    )
    IDX, END, PREFIX, CTX, _, _, MARKETS = merger.extend()
    assert IDX[B] == pd.Timestamp("2026-10-12") and END - B == 39
    merger.NativeBook.overnight = merger.overnight
    gold = {api: merged_gold(api) for api in ("fund_daily", "fund_adj", "fund_div")}
    with rt.engine.override(funds52, "raw", lambda code, api: gold[api]):
        MARKETS["518880.SH"] = funds52.FundMarket(IDX[A - 1 : END + 1], ("518880.SH",))
    destination = OUT
    with TemporaryDirectory(dir=RUN) as staging:
        OUT = Path(staging) / "results"
        with ProcessPoolExecutor(3, mp_context=get_context("fork")) as pool:
            list(pool.map(replay, [(arm, p) for arm in BASES for p in (0, 1)]))
        if destination.exists():
            for path in OUT.rglob("*"):
                if path.is_file():
                    existing = destination / path.relative_to(OUT)
                    if not existing.is_file() or digest(existing) != digest(path):
                        raise ValueError(
                            f"Replay differs from persisted journal: {existing}"
                        )
        else:
            OUT.rename(destination)

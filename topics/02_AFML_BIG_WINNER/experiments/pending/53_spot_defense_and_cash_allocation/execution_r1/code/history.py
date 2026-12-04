"""Execute the two registered historical phases and reconcile independent subledgers."""

import multiprocessing as mp
import tempfile
from dataclasses import asdict

from shared53 import CFG, ROOT, assert_static_parity, benchmark, folder, old, read, rt
import numpy as np
import pandas as pd
import json
from pathlib import Path
from books53 import StaticStockBook, CashReturnBook


def frame(rows, fields):
    return pd.DataFrame.from_records(rows, columns=fields.split())


def save(name, phase, frames, errors):
    dest = folder(name, phase)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / name
        stage.mkdir()
        for key, data in frames.items():
            data.to_parquet(stage / (key + ".parquet"), index=False, compression="zstd")
        (stage / "receipt.json").write_text(
            json.dumps(
                dict(
                    name=name,
                    phase=phase,
                    days=len(frames["daily"]),
                    registration=rt.engine.digest(ROOT / "registration.sha256"),
                    stock_audit=errors,
                ),
                indent=2,
            )
        )
        if dest.exists():
            entries = {p.name for p in stage.iterdir()}
            if entries != {p.name for p in dest.iterdir()} or any(
                rt.engine.digest(stage / key) != rt.engine.digest(dest / key)
                for key in entries
            ):
                raise ValueError(
                    f"Replayed shard differs from existing delivery: {dest}"
                )
            return
        stage.rename(dest)


def static_variants(base, phase, arm, errors):
    variants, drift = {}, {}
    assets = ["FULL"] if arm.endswith("FULL") else ["CASH", "BOND", "MIX"]
    for asset in assets:
        name = arm.split("_")[0] + "_" + asset
        f = base.copy()
        d = f["stock_daily"].copy()
        if asset == "CASH":
            d[["cash", "nav"]] += 1_000_000
        if asset in ("BOND", "MIX"):
            src = old({"BOND": "F01", "MIX": "F04"}[asset], phase)
            f.update(
                {p.stem: pd.read_parquet(p) for p in src.glob("treasury*.parquet")}
            )
            l = f["treasury"]
            assert l.i.equals(d.i) and l.to_fund_cents.eq(0).all()
            d["cash"] += l.reserve_cash
            d["receivable"] += l.fund_claims
            d["etf_value"] = l.fund_value
            d["nav"] += l.reserve_cash + l.fund_claims + l.fund_value
            d["fee"] += l.fee_cents / 100
            d["min_triggers"] += l.min_fees
            for k in ("plan", "matched", "trades"):
                d[k] += l[k]
        f["daily"] = d
        np.testing.assert_allclose(
            d.nav,
            d.cash + d.receivable + d.stock_value + d.get("etf_value", 0),
            rtol=0,
            atol=0.005,
        )
        variants[asset] = f
        if name.startswith("R5"):
            src = old({"CASH": "C04", "BOND": "F01", "MIX": "F04"}[asset], phase)
            from diagnostics53 import STOCK_TABLES

            keys = ["daily", *STOCK_TABLES] + (
                ["stock_daily", "treasury_positions"] if asset != "CASH" else []
            )
            drift[asset] = {k: read(src, k) for k in keys}
    if assets != ["FULL"]:
        assert_static_parity(variants, drift or None)
    for asset, f in variants.items():
        save(arm.split("_")[0] + "_" + asset, phase, f, errors)


def parking(book, f, sc):
    log = book.log
    for k, cols in [
        ("requests", "i request_id equity_fraction request"),
        ("deposits", "i request_id leg sleeve cents"),
        ("locks", "i leg sleeve cents"),
        ("balances", "i ridge h5 locked"),
    ]:
        f["parking_" + k] = frame(log["parking_" + k], cols)
    cols = "request_id assigned_session leg sleeve cents"
    a = f["parking_assignments"] = pd.DataFrame(
        [asdict(x) for x in log["parking_assignments"]], columns=cols.split()
    )
    p = f["parking_payments"] = pd.DataFrame(
        [
            asdict(x.claim)
            | dict(
                paid_session=x.paid_session,
                paid_sleeve=x.paid_sleeve,
                wait=x.waiting_sessions,
            )
            for x in log["parking_payments"]
        ],
        columns=(cols + " paid_session paid_sleeve wait").split(),
    )
    c = f["parking_censored"] = pd.DataFrame(
        [asdict(x) | dict(age=age) for x, age in log["parking_censored"]],
        columns=(cols + " age").split(),
    )
    dep = f["parking_deposits"]
    rows = [
        (x.i, x.sleeve + (book.rs if x.leg == "h5" else 0), "withheld", x.cents)
        for x in dep.itertuples()
    ]
    rows.extend(
        (
            x.paid_session,
            x.paid_sleeve + (book.rs if x.leg == "h5" else 0),
            "released",
            x.cents,
        )
        for x in p.itertuples()
    )
    transfers = frame(rows, sc["transfers"])
    f["transfers"] = transfers.sort_values(["i", "p"], kind="stable").reset_index(
        drop=True
    )

    def grouped(df):
        return df.groupby("request_id").cents.sum().astype("int64")

    net = (
        grouped(a).subtract(grouped(p), fill_value=0).subtract(grouped(c), fill_value=0)
    )
    assert net.notna().all() and net.eq(0).all()
    l = f["parking_balances"].set_index("i")
    outside = l.sum(axis=1)
    money = (
        dep.groupby("i")
        .cents.sum()
        .sub(p.groupby("paid_session").cents.sum(), fill_value=0)
        .reindex(l.index, fill_value=0)
        .cumsum()
    )
    np.testing.assert_array_equal(outside, money)
    for col in ["cash", "nav"]:
        np.testing.assert_allclose(
            f["daily"][col] - f["stock_daily"][col], outside / 100, rtol=0, atol=0.005
        )


def run(task):
    arm, phase = task
    static = arm in CFG["static_arms"]
    book = (
        StaticStockBook(CTX, CFG, arm, phase)
        if static
        else CashReturnBook(CTX, CFG, arm, phase, VOL)
    )
    for i in range(book.a, book.b + 1):
        book.step(i)
    sc = rt.engine.SCHEMA | rt.engine.EXTRA
    f = {k: frame(book.log[k], sc[k]) for k in rt.TABLES}
    if static:
        f["stock_daily"] = f["daily"]
        f["corridor_tranches"] = frame(
            book.log["corridor_tranches"], "i p direction cents tranche"
        )
    else:
        f["stock_daily"] = frame(book.log["stock_daily"], sc["daily"])
        parking(book, f, sc)
    errors = rt.audit(book, f | dict(daily=f["stock_daily"]))
    if static:
        static_variants(f, phase, arm, errors)
    else:
        save(arm, phase, f, errors)
    print(arm, phase, "audited", flush=True)


if __name__ == "__main__":
    CTX = rt.engine.context()
    VOL = benchmark().pct_change(fill_method=None).rolling(20).std(ddof=1) * np.sqrt(
        252
    )
    with mp.get_context("fork").Pool(4) as pool:
        pool.map(
            run,
            [
                (arm, ph)
                for ph in (0, 1)
                for arm in ("R5_CASH", "R10_CASH", "R10_FULL", "P_LEG", "P_SLEEVE")
            ],
            chunksize=1,
        )

"""Replay from inception with an open-ended schedule until the last frozen ranking."""

import multiprocessing as mp
from shared53 import CFG, OUT, csv, folder, old, rt
import pandas as pd
from history import frame
from books53 import StaticStockBook
from funds52 import FundBook, FundMarket
from controls52 import ControlBook
from signals52 import Inputs
from diagnostics53 import assert_continuous_prefix


def run(args):
    arm, ph = args
    new = arm in CFG["static_arms"]
    dest = folder(arm, ph) if new else old(arm, ph)
    finite = {p.stem: pd.read_parquet(p) for p in dest.glob("*.parquet")}
    asset = CFG["static_arms"][arm]["defense"] if new else None
    if new:
        book = StaticStockBook(CTX, CFG, arm, ph)
    elif arm.startswith("F"):
        book = FundBook(CTX, FUNDS, arm, ph)
    elif arm == "S01":
        book = ControlBook(CTX, INPUTS, arm, ph)
    else:
        book = rt.plain_book(CTX, arm, ph)
    book.b = max(CTX[1]) + 21  # The cutoff below never suppresses a rotation.
    stop = max(CTX[1])
    for i in range(book.a, stop + 1):
        book.step(i)
    sc = rt.engine.SCHEMA | rt.engine.EXTRA
    f = {k: frame(book.log[k], sc[k]) for k in rt.TABLES}
    if hasattr(book, "supplement"):
        book.supplement(f)
    if new:
        f["stock_daily"] = f["daily"]
        f["daily"] = f["daily"].copy()
        f["corridor_tranches"] = frame(
            book.log["corridor_tranches"], "i p direction cents tranche"
        )
        d = f["daily"]
        if asset == "CASH":
            d[["cash", "nav"]] += 1e6
        if asset in ("BOND", "MIX"):
            # Static defense has no transfers after inception. All these dates are ordinary in both paths.
            for k, t in finite.items():
                if k.startswith("treasury"):
                    f[k] = t[t.i <= stop].copy()
            l = f["treasury"]
            assert l.to_fund_cents.eq(0).all() and l.i.equals(d.i)
            d["cash"] += l.reserve_cash
            d["receivable"] += l.fund_claims
            d["etf_value"] = l.fund_value
            d["nav"] += l.reserve_cash + l.fund_claims + l.fund_value
            d["fee"] += l.fee_cents / 100
            d["min_triggers"] += l.min_fees
            for k in ["plan", "matched", "trades"]:
                d[k] += l[k]
    if new:
        finite["corridor_tranches"]["tranche"] = finite[
            "corridor_tranches"
        ].tranche.map(tuple)
    assert_continuous_prefix(f, finite)
    safe = int(finite["daily"].loc[finite["daily"].date.eq("2026-09-18"), "i"].iloc[0])
    sub = OUT / "continuous" / f"p{ph}" / arm
    sub.mkdir(exist_ok=True, parents=True)
    for k, t in f.items():
        if "i" in t and (not t.empty or k in finite):
            t[t.i > safe].to_parquet(
                sub / (k + ".parquet"), index=False, compression="zstd"
            )
    delta = (
        f["daily"]
        .merge(finite["daily"], on=["i", "date"], suffixes=("", "_finite"))
        .query("i>@safe")
        .copy()
    )
    delta["nav_difference"] = delta.nav - delta.nav_finite
    delta["arm"] = arm
    delta["phase"] = ph
    return delta[["arm", "phase", "date", "nav", "nav_finite", "nav_difference"]]


if __name__ == "__main__":
    CTX = rt.engine.context()
    days = rt.engine.parent.DAYS
    INPUTS = Inputs(CTX)
    FUNDS = FundMarket(
        days[(days >= "2021-01-08") & (days <= "2026-10-12")],
        ("511010.SH", "518880.SH"),
    )
    names = [
        *CFG["forward"]["candidates"],
        *CFG["forward"]["reference_accounts"],
        *CFG["forward"]["band_event_controls"],
    ]
    with mp.get_context("fork").Pool(4, maxtasksperchild=4) as pool:
        tables = pool.map(run, [(arm, p) for p in (0, 1) for arm in names], chunksize=1)
    csv("continuous_overlap", pd.concat(tables))

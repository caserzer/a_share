"""Check persisted shards, registered comparisons and continuous coverage before sealing."""

import json
import numpy as np
import pandas as pd
from shared53 import ROOT, OUT, CFG, rt, read, folder, assert_static_parity, old


def load_tables(dest):
    return {p.stem: pd.read_parquet(p) for p in dest.glob("*.parquet")}


def main():
    metrics = pd.read_csv(OUT / "account_metrics.csv").set_index(["phase", "arm"])
    names = [*CFG["static_arms"], *CFG["parking"]["arms"]]
    snapshots = 0
    for ph in (0, 1):
        for n in names:
            dest = folder(n, ph)
            d = read(dest, "daily")
            assert len(d) == 1391 and d.date.is_unique and d.i.is_monotonic_increasing
            assert (d.date.iloc[0], d.date.iloc[-2], d.date.iloc[-1]) == (
                "2021-01-11",
                "2026-10-09",
                "2026-10-12",
            )
            snapshots += len(d)
            np.testing.assert_allclose(
                d.nav,
                d.cash + d.stock_value + d.receivable + d.get("etf_value", 0),
                atol=0.005,
                rtol=0,
            )
            m = metrics.loc[ph, n]
            assert (
                abs(d.nav.iloc[-1] - m.terminal_nav) < 0.005
                and abs((d.nav.iloc[-1] / 5e6 - 1) - m.net) < 1e-12
            )
            receipt = json.loads((dest / "receipt.json").read_text())
            assert receipt["registration"] == rt.engine.digest(
                ROOT / "registration.sha256"
            )
            assert (
                receipt["stock_audit"]["shares"] == 0
                and max(receipt["stock_audit"].values()) < 0.005
            )
        for schedule in ("R5", "R10"):
            variants = {
                a: load_tables(folder(schedule + "_" + a, ph))
                for a in ["CASH", "BOND", "MIX"]
            }
            drift = (
                {
                    a: load_tables(old(b, ph))
                    for a, b in zip(variants, ["C04", "F01", "F04"])
                }
                if schedule == "R5"
                else None
            )
            assert_static_parity(variants, drift)
        g = pd.read_parquet(OUT / f"g01_lots_p{ph}.parquet")
        np.testing.assert_allclose(g.pnl, g.realized + g.unrealized, rtol=0, atol=0.005)
        assert abs(g.pnl.sum() - (metrics.loc[ph, "C00"].terminal_nav - 5e6)) < 0.005
    q = pd.read_csv(OUT / "paired.csv")
    assert len(q) == 42 and set(zip(q.candidate, q.control)) == {
        tuple(x) for v in CFG["contrasts"].values() for x in v
    }
    assert len(pd.read_csv(OUT / "monthly_paired.csv")) == 42 * 68
    assert len(pd.read_csv(OUT / "contrast_periods.csv")) == 42 * 3
    streams = pd.read_csv(OUT / "forward_streams.csv")
    assert (
        len(streams) == 64 and not streams.duplicated(["track", "arm", "phase"]).any()
    )
    ov = pd.read_csv(OUT / "continuous_overlap.csv")
    assert len(ov) == 32 * 8 and ov.date.max() == "2026-10-08"
    for cap in (5000000, 20000000):
        t = pd.read_parquet(OUT / f"parent_{cap}_external.parquet")
        np.testing.assert_allclose(
            t.planned_buy_cny - t.actual_buy_cny,
            t.lot_cny + t.other_cny,
            rtol=0,
            atol=0.005,
        )
        np.testing.assert_allclose(
            t.other_cny,
            t.plan_to_funded_cny
            + t.direction_blocked_cny
            + t.cash_feedback_cny
            + t.residual_cny,
            rtol=0,
            atol=0.005,
        )
        inv = pd.read_parquet(OUT / f"parent_{cap}_inventory.parquet")
        assert len(inv) == 1391
    print(
        f"Verified {len(names) * 2} historical books, {snapshots} valuations, {len(q)} paired estimates, 32 continuous prefixes and {len(streams)} forward streams."
    )


if __name__ == "__main__":
    main()

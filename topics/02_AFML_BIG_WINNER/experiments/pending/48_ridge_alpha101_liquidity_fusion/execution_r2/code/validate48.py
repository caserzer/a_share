"""Validate the joint signal clock, real broker fixtures, parity of the production A path, and relay clock."""

import sys
import numpy as np
import pandas as pd
from account48 import F0, RESULT, DAYS
from orders48 import clear
from broker47 import charges
from paths47 import PRIVATE
import features47


def source_features():
    features47.OUT = F0
    fields = features47.raw_features(PRIVATE, "300")
    g = pd.read_parquet(F0 / "universe.parquet")
    np.testing.assert_array_equal(g.signal_date, DAYS[g.entry_idx.to_numpy() - 1])
    checks = []
    for col in ["amihud20_raw", "adv20_raw"]:
        x = features47.take(fields[col], g)
        np.testing.assert_allclose(x, g[col], rtol=0, atol=0, equal_nan=True)
        checks.append(
            dict(
                field=col,
                stock_dates=len(x),
                valid=int(np.isfinite(x).sum()),
                max_abs_difference=0,
            )
        )
    pd.DataFrame(checks).to_csv(F0 / "raw_features_parity.csv", index=False)


def fixtures():
    prices = np.array([10.0, 17.0])
    star = np.array([False, True])
    ok = np.ones(2, bool)
    joint_cash = np.array([2410.0, 15000.0])
    leg_cash = joint_cash.copy()
    pos = np.zeros((2, 2))
    separate = pos.copy()
    for day, (dq, qty) in enumerate(
        [
            ([260, 0], [0, 390]),
            ([100, 0], [0, 330]),
            ([-200, 0], [0, -201]),
            ([-37, 0], [0, 0]),
        ]
    ):
        intents = {0: np.array(dq, dtype=float), 1: np.array(qty, dtype=float)}
        if (
            day == 2
        ):  # Separate record-date owners receive identical dividends in both representations.
            joint_cash += pos @ np.array([0.2, 0.4])
            leg_cash += separate @ np.array([0.2, 0.4])
        joint_cash, fills, _ = clear(
            intents, pos, joint_cash, prices, ok, ok, star, "2024-05-06", ["A", "B"]
        )
        for j, f in fills.items():
            pos[:, j] += f[0]
        for p in range(2):
            cash, fill, _ = clear(
                {p: intents[p][p : p + 1]},
                separate[p : p + 1],
                leg_cash[p : p + 1],
                prices,
                ok,
                ok,
                star,
                "2024-05-06",
                ["A", "B"],
            )
            leg_cash[p] = cash[0]
            if p in fill:
                separate[p, p] += fill[p][0][0]
        np.testing.assert_array_equal(pos, separate)
        np.testing.assert_array_equal(joint_cash, leg_cash)
    assert charges(1000, "2023-08-28", False) == (5, 0.01, 0.5)


def check_results():
    cov = pd.read_csv(F0 / "coverage.csv")
    assert (cov.ridge == cov.joint).all()
    checks = []
    for cap in [2000000, 5000000, 20000000]:
        for seg in [1, 2]:
            p = RESULT / "books/A" / str(cap) / str(seg)
            ref = F0 / "ep47_replay/books/300/A" / str(cap) / str(seg)
            x, y = [pd.read_parquet(z / "daily.parquet") for z in [p, ref]]
            for col in [
                "date",
                "nav",
                "cash",
                "stock_value",
                "receivable",
                "positions",
            ]:
                np.testing.assert_array_equal(x[col], y[col])
            np.testing.assert_array_equal(np.rint(x.fee * 100), np.rint(y.fee * 100))
            checks.append((cap, seg, len(x), 0, 0))
    pd.DataFrame(
        checks, columns="capital segment days nav_error cash_error".split()
    ).to_csv(F0 / "general_engine_A.csv", index=False)
    sums = []
    for seg in [1, 2]:
        base = RESULT / "books/B_exit5/20000000" / str(seg)
        r = pd.read_parquet(base / "relay.parquet")
        a = pd.read_parquet(base / "allocations.parquet")
        amts = pd.read_parquet(base / "orders.parquet")[["i", "j", "price"]]
        arm = a.merge(amts, on=["i", "j"], validate="m:1")
        seal = r[r.event == "sealed_buy"].assign(execution=lambda df: df.i + 1)
        submitted = r[r.event == "submitted"]
        keys = ["i", "phase", "j", "origin"]
        sold = r[r.event == "confirmed_sale"].copy()
        ss = r[r.event == "sealed_sell"].copy()
        ss.i += 1
        s = sold.merge(
            ss[keys + ["available"]],
            on=keys,
            how="left",
            validate="1:1",
            suffixes=("", "_sealed"),
        )
        # Gross late liquidations at or beyond the rotation may also be regular sells.
        inside = s.i < s.origin + 10
        assert (
            s.loc[inside, "available_sealed"].notna().all()
            and (s.loc[inside, "available"] <= s.loc[inside, "available_sealed"]).all()
        )
        assert (seal.i >= seal.origin + 5).all() and (
            seal.execution < seal.origin + 10
        ).all()
        binds = r[r.event == "bound_candidate"]
        assert (binds.i == binds.origin + 4).all()
        assert not binds.duplicated(["phase", "origin", "j"]).any()
        assert len(
            seal.merge(
                binds[["phase", "origin", "j"]],
                on=["phase", "origin", "j"],
                validate="m:1",
            )
        ) == len(seal)
        revenue = sold.groupby(["phase", "origin", "i"]).cents.sum()
        spend = seal.groupby(["phase", "origin", "i"]).cents.sum()
        assert (spend <= revenue.reindex(spend.index)).all()
        sealed = seal[keys + ["available", "cents"]].copy()
        sealed.i += 1
        su = submitted.merge(
            sealed, on=keys, how="left", validate="1:1", suffixes=("", "_sealed")
        )
        assert (su.available <= su.available_sealed).all()
        buys = r[r.event == "filled_buy"].merge(
            arm[["i", "phase", "j", "price", "flow", "fee"]],
            on=["i", "phase", "j"],
            validate="1:1",
        )
        assert (buys.i >= buys.origin + 6).all()
        assert (100 * (buys.price * buys.flow + buys.fee) <= buys.cents + 0.0001).all()
        sums.append(
            dict(
                segment=seg,
                bound=len(binds),
                sold_tranches=len(sold),
                sealed_buys=len(seal),
                submitted=len(submitted),
                filled=len(buys),
                min_buy_age=int((buys.i - buys.origin).min()),
                max_buy_age=int((buys.i - buys.origin).max()),
            )
        )
    pd.DataFrame(sums).to_csv(RESULT / "relay_checks.csv", index=False)


if __name__ == "__main__":
    fixtures()
    source_features() if sys.argv[1] == "features" else check_results()

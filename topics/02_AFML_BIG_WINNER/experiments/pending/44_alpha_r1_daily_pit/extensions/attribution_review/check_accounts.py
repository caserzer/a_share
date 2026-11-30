"""Audit 2022 transaction costs and the execution grid with frozen CSI300 Alpha101 H5 state scores."""
import hashlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
EP = HERE.parents[1]
sys.path.insert(0, str(EP / "code"))
from account44 import FEE, SEG300, kernel, market, market_receipt, run_book, target_grid
from core42 import monthly
from paired44 import stats

SOURCE = EP / "outputs/signals/alpha101/h5/300.parquet"
ORIGINAL = EP / "outputs/accounts/alpha101/300/h5/H5"
ANNUAL = EP / "extensions/annual_reset_alpha101_h5"
FEES = ["zero", "paper", "project"]
SPECS = [("Top10", 5), ("D10", 5), ("Top10", 10), ("D10", 10)]


def check_grid(market_data, replay, targets, signal_hash):
    reference_dates = pd.read_parquet(EP / "outputs/inference/paired_months.parquet")
    criteria = {"family": "alpha101", "pool": "300", "arm": "state", "baseline": "rolling",
                "signal_h": 5, "seats": "Top10", "hold": 5, "fee_scheme": "paper"}
    reference_dates = reference_dates.loc[reference_dates[list(criteria)].eq(pd.Series(criteria)).all(axis=1)]
    reference_dates = reference_dates.assign(segment=reference_dates.segment.astype(int))
    reference_dates = reference_dates.set_index(["segment", "month"]).sort_index()
    assert reference_dates.groupby(level=0).size().to_dict() == {1: 49, 2: 18}
    assert reference_dates.index.is_unique
    expected_endpoints = {1: ("2021-02", "2025-02"), 2: ("2025-04", "2026-09")}
    for seg, (first, last) in expected_endpoints.items():
        assert list(reference_dates.loc[seg].index[[0, -1]]) == [first, last]
    rows = []
    for scheme in FEES:
        results = {}
        for seats, hold in SPECS:
            blocks = []
            for segment, span in enumerate(SEG300, 1):
                daily, trades, _ = run_book(market_data, replay, targets[seats], span, hold, FEE[scheme])
                assert daily.index[0] == pd.Timestamp(span[0]) and daily.index[-1] == pd.Timestamp(span[2])
                if (seats, hold) == ("Top10", 5):
                    archive = ORIGINAL / "Top10/state" / scheme
                    assert pd.read_csv(archive / "complete.csv").signal_sha256.eq(signal_hash).all()
                    pd.testing.assert_frame_equal(daily, pd.read_parquet(archive / f"daily_{segment}.parquet"),
                                                  check_exact=True)
                    pd.testing.assert_frame_equal(trades.reset_index(drop=True),
                                                  pd.read_parquet(archive / f"trades_{segment}.parquet"),
                                                  check_exact=True)
                blocks.append(monthly(daily, market_data.days).reset_index().assign(segment=segment))
            matches = pd.concat(blocks).set_index(["segment", "month"]).sort_index()
            pd.testing.assert_index_equal(matches.index, reference_dates.index)
            results[seats, hold] = matches
        base = results["Top10", 5]
        if scheme == "paper":
            np.testing.assert_allclose(base.net, reference_dates.arm_net, rtol=0, atol=1e-14)
        for (seats, hold), matches in results.items():
            diff = ((matches.net - base.net) * 1e4).rename("diff_bp").reset_index()
            sampling = stats(diff, with_interval=True)
            rows.append(dict(signal_h=5, seats=seats, hold=hold, fee_scheme=scheme, common_months=len(matches),
                             first_month=matches.index[0][1], last_month=matches.index[-1][1],
                             mean_monthly_net_bp=1e4*matches.net.mean(),
                             mean_monthly_external_turnover=matches.turnover.mean(),
                             mean_monthly_paid_fee_bp=1e4*matches.fee.mean(),
                             net_diff_vs_top10_h5_bp=sampling["net_bp"],
                             lower_95_bp=sampling["lo_bp"], upper_95_bp=sampling["hi_bp"],
                             turnover_ratio_vs_top10_h5=matches.turnover.mean()/base.turnover.mean(),
                             paid_fee_ratio_vs_top10_h5=(matches.fee.mean()/base.fee.mean() if scheme != "zero" else np.nan)))
    return pd.DataFrame(rows)


def check_annual_costs(market_data, replay, targets):
    year = market_data.days[market_data.days.year == 2022]
    assert (year[0], year[-1], len(year)) == (pd.Timestamp("2022-01-04"), pd.Timestamp("2022-12-30"), 242)
    reference = pd.read_parquet(ANNUAL / "daily.parquet", filters=[("year", "=", 2022)])
    rows = []
    for arm, seats in [("state", "Top10"), ("equal", "Pool")]:
        for scheme in FEES:
            reset, _, _ = run_book(market_data, replay, targets[seats], (year[0], year[-1], year[-1]), 5, FEE[scheme])
            carry = pd.read_parquet(ORIGINAL / seats / arm / scheme / "daily_1.parquet")
            if scheme == "paper":
                archived = reference[reference.arm == arm].set_index("date")
                np.testing.assert_array_equal(reset.index, archived.index)
                np.testing.assert_array_equal(reset.to_numpy(), archived[reset.columns].to_numpy())
            for scope, prior, window in [("annual_reset", 1., reset),
                                         ("carry_from_2021", carry.loc[:"2021-12-31", "nav"].iloc[-1], carry.loc["2022"])]:
                assert window.index.equals(year.rename("date"))
                rows.append(dict(scope=scope, arm=arm, fee_scheme=scheme, first_date=window.index[0],
                                 last_date=window.index[-1], sessions=len(window), opening_nav=prior,
                                 net_return=window.nav.iloc[-1]/prior-1, paid_fee_over_opening_nav=window.fee.sum()/prior,
                                 external_turnover=(window.buy+window.sell).sum()/prior,
                                 average_cash_fraction=(window.cash/window.nav).mean()))
    rows = pd.DataFrame(rows)
    zero = rows[rows.fee_scheme=="zero"].set_index(["scope","arm"]).net_return.rename("zero_return")
    rows = rows.join(zero, on=["scope","arm"])
    rows["zero_minus_net_return"] = rows.zero_return-rows.net_return
    equal = rows[rows.arm=="equal"].set_index(["scope","fee_scheme"]).net_return.rename("equal_return")
    rows = rows.join(equal, on=["scope","fee_scheme"])
    rows["excess_equal"] = rows.net_return-rows.equal_return
    return rows


def main():
    with SOURCE.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        source.seek(0)
        scores = pd.read_parquet(source, columns=["entry_idx", "signal_date", "instrument", "state"])
    m = market(False)
    market_receipt(m, "300")
    assert np.array_equal(scores.signal_date.to_numpy(), m.days.to_numpy()[scores.entry_idx-1])
    replay = kernel()
    targets = {seats: target_grid(m, scores, "equal" if seats=="Pool" else "state", seats)
               for seats in ["Top10","D10","Pool"]}
    grid = check_grid(m, replay, targets, digest)
    costs = check_annual_costs(m, replay, targets)
    grid.to_csv(HERE / "execution_grid.csv", index=False)
    costs.to_csv(HERE / "costs_2022.csv", index=False)


if __name__ == "__main__":
    main()

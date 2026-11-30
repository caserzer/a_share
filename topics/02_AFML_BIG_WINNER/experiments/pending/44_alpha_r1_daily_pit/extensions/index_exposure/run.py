"""Compare the EP44 state and rolling accounts with matching CSI300 total returns."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ANNUAL = HERE.parent / "annual_reset_alpha101_h5"
sys.path.insert(0, str(ROOT / "code"))
from account_summary44 import total_return_indices


def daily_pairs(index):
    levels = pd.read_parquet(ANNUAL / "daily.parquet").pivot(index="date", columns="arm", values="nav")
    levels = levels[["state", "rolling", "equal"]].sort_index()
    levels["index"] = index.loc[levels.index]
    calendar = pd.read_csv(ROOT / "outputs/account_summary/calendar_300.csv", parse_dates=["date"])
    saved = pd.read_csv(ANNUAL / "accounts.csv").set_index(["year", "arm"])
    intervals = []
    for year, group in levels.groupby(levels.index.year):
        # The first observation is the first close. The final observation is an open.
        closes = group.iloc[:-1]
        dates = calendar.date[calendar.date.between(closes.index[0], closes.index[-1])]
        assert np.array_equal(closes.index.to_numpy(), dates.to_numpy())
        changes = closes.pct_change(fill_method=None).iloc[1:]
        compounded = (1 + changes).prod() - 1
        for arm in ["state", "rolling", "equal"]:
            reference = saved.loc[(year, arm)]
            np.testing.assert_allclose(compounded[[arm, "index"]],
                                       [reference.net_index_window, reference.index_net], atol=1e-13)
        intervals.append(changes.assign(segment=year))
    return pd.concat(intervals)


def monthly_pairs(index):
    raw = pd.read_parquet(ROOT / "outputs/inference/paired_months.parquet")
    pair = raw.query("family=='alpha101' and pool=='300' and signal_h==5 and hold==5 "
                     "and seats=='Top10' and fee_scheme=='paper' and arm=='state' and baseline=='rolling'")
    cal = pd.read_csv(ROOT / "outputs/account_summary/calendar_300.csv", parse_dates=["date"])
    ends = cal.date.groupby(cal.date.dt.to_period("M")).last()
    account_root = ROOT / "outputs/accounts/alpha101/300/h5/H5"
    intervals = []
    for segment, group in pair.groupby("segment"):
        labels = pd.PeriodIndex(group.month, freq="M").sort_values()
        first, last = pd.DatetimeIndex(ends.loc[labels - 1]), pd.DatetimeIndex(ends.loc[labels])
        # Ensure the archive really contains both closing marks within this segment.
        levels = {}
        for arm in ["state", "rolling", "equal"]:
            seats = "Pool" if arm == "equal" else "Top10"
            daily = pd.read_parquet(account_root / seats / arm / "paper" / f"daily_{segment}.parquet")
            levels[arm] = daily.iloc[:-1].nav
        levels["index"] = index
        changes = pd.DataFrame({k: v.loc[last].to_numpy() / v.loc[first].to_numpy() - 1
                                for k, v in levels.items()}, index=last.rename("date"))
        saved = group.sort_values("month")
        np.testing.assert_allclose(changes[["state", "rolling"]], saved[["arm_net", "base_net"]], atol=1e-14)
        assert (np.diff(labels.asi8) == 1).all()
        intervals.append(changes.assign(segment=segment))
    return pd.concat(intervals)


def regression(frame, arm, lags):
    """OLS with Newey-West standard errors, excluding lags across account resets."""
    m = frame["index"].to_numpy()
    y = frame[arm].to_numpy()
    x = np.column_stack((np.ones(len(m)), m))
    intercept, beta = np.linalg.lstsq(x, y, rcond=None)[0]
    residual = y - intercept - beta * m
    scores = x * residual[:, None]
    meat = scores.T @ scores
    for rows in frame.groupby("segment").indices.values():
        local = scores[rows]
        for lag in range(1, lags + 1):
            products = local[lag:].T @ local[:-lag]
            meat += (1 - lag / (lags + 1)) * (products + products.T)
    bread = np.linalg.inv(x.T @ x)
    se_alpha, se_beta = np.sqrt(np.diag(bread @ meat @ bread) * len(y) / (len(y) - 2))
    corr = np.corrcoef(y, m)[0, 1]
    result = dict(periods=len(y), beta=beta, beta_low=beta-1.96*se_beta, beta_high=beta+1.96*se_beta,
                  correlation=corr, r_squared=corr**2, vol_ratio=y.std()/m.std(),
                  intercept_bp=intercept*10000, intercept_low_bp=(intercept-1.96*se_alpha)*10000,
                  intercept_high_bp=(intercept+1.96*se_alpha)*10000)
    for label, mask in [("up", m > 0), ("down", m < 0)]:
        result[f"{label}_count"] = int(mask.sum())
        result[f"{label}_index_mean"] = m[mask].mean()
        result[f"{label}_arm_mean"] = y[mask].mean()
    return result


def main():
    index = total_return_indices()["300"]
    assert index.index.is_unique
    records, pairs = [], []
    for frequency, frame, lags in [("day", daily_pairs(index), 5), ("month", monthly_pairs(index), 2)]:
        assert frame.notna().all().all() and frame.index.is_monotonic_increasing and frame.index.is_unique
        frame["state_minus_rolling"] = frame["state"] - frame["rolling"]
        pairs.append(frame.assign(frequency=frequency))
        samples = [("all", frame)]
        if frequency == "day":
            samples.append(("full_years_2022_2025", frame.loc[frame.index.year.isin(range(2022, 2026))]))
            samples.extend(frame.groupby(frame.index.year))
            # Fit the scale on earlier returns, then hold it fixed on the 2025 window.
            before = frame.loc[frame.index.year < 2025]
            test = frame.loc[frame.index.year == 2025]
            scale = regression(before, "state", lags)["beta"]
            scaled_net = (1 + scale * test["index"]).prod() - 1
            pd.DataFrame([dict(fit_start=before.index.min(), fit_end=before.index.max(),
                               matched_daily_returns=len(test), prior_beta=scale,
                               index_net=(1 + test["index"]).prod()-1,
                               scaled_index_net=scaled_net, state_net=(1 + test["state"]).prod()-1)]
                         ).to_csv(HERE / "market_only_2025.csv", index=False)
        for name, sample in samples:
            for arm in ["state", "rolling", "equal", "state_minus_rolling"]:
                records.append(dict(frequency=frequency, sample=name, arm=arm,
                                    **regression(sample, arm, lags)))
    pd.concat(pairs).reset_index().to_csv(HERE / "paired_returns.csv", index=False)
    pd.DataFrame(records).to_csv(HERE / "metrics.csv", index=False)


if __name__ == "__main__":
    main()

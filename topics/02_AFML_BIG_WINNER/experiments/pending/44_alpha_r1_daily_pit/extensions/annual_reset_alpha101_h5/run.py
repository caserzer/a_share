"""Replay the frozen EP44 CSI300 Alpha101 H5 accounts from cash each calendar year."""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "code"))
from account44 import FEE, OUT, kernel, market, market_receipt, run_book, target_grid
from account_summary44 import period, total_return_indices
from core42 import monthly
from paired44 import stats

ARMS = ["state", "rolling", "static", "random", "equal"]
SOURCE = OUT / "signals/alpha101/h5/300.parquet"
ARCHIVE = OUT / "accounts/alpha101/300/h5/H5"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def registered_months(calendar, archives):
    spec = dict(family="alpha101", pool="300", signal_h=5, hold=5, seats="Top10",
                fee_scheme="paper", arm="state", baseline="rolling")
    def select(frame):
        return frame.loc[frame[list(spec)].eq(pd.Series(spec)).all(axis=1)]

    months = select(pd.read_parquet(OUT / "inference/paired_months.parquet")).sort_values("month").copy()
    contrasts = pd.read_csv(OUT / "inference/contrasts.csv", dtype={"pool": str})
    original = select(contrasts).set_index("segment").loc["all"]
    assert len(months) == months.month.nunique() == original.months
    np.testing.assert_allclose((months.arm_net - months.base_net) * 10000, months.diff_bp)
    for segment, pair in months.groupby("segment"):
        for arm, column in [("state", "arm_net"), ("rolling", "base_net")]:
            ledger = pd.read_parquet(archives[arm] / f"daily_{segment}.parquet")
            rebuilt = monthly(ledger, calendar)["net"]
            assert rebuilt.index.to_list() == pair.month.to_list()
            np.testing.assert_allclose(rebuilt, pair[column], rtol=0, atol=1e-14)
    overall = stats(months, with_interval=True)
    np.testing.assert_allclose([overall[k] for k in ("net_bp", "lo_bp", "hi_bp")],
                               [original.net_bp, original.lo_bp, original.hi_bp])
    months["year"] = months.month.str[:4].astype(int)
    by_year = []
    for year, group in months.groupby("year"):
        result = stats(group, with_interval=True)
        by_year.append(dict(year=year, months=result["months"], first_month=group.month.min(),
                            last_month=group.month.max(), state_leading_months=result["positive_months"],
                            mean_diff_bp=result["net_bp"], lower_95_bp=result.get("lo_bp"),
                            upper_95_bp=result.get("hi_bp"), interval_status=result["interval_status"]))
    pd.DataFrame(by_year).to_csv(HERE / "original_months_by_year.csv", index=False)
    return dict(months=len(months), mean_diff_bp=original.net_bp,
                lower_95_bp=original.lo_bp, upper_95_bp=original.hi_bp)


def main():
    config = json.loads((ROOT / "config.json").read_text())
    scores = pd.read_parquet(SOURCE, columns=["signal_date", "entry_idx", "instrument", *ARMS[:-1]])
    m = market(False)
    market_receipt(m, "300")
    fn = kernel()
    fees = FEE["paper"]
    np.testing.assert_array_equal(m.days.to_numpy()[scores.entry_idx - 1], scores.signal_date.to_numpy())
    assert not scores.duplicated(["entry_idx", "instrument"]).any()
    first = m.days[scores.entry_idx.min()]
    last = pd.Timestamp(config["historical_endpoint"])
    days = m.days[(m.days >= first) & (m.days <= last)]
    assert last == days[-1]
    assert np.array_equal(np.unique(scores.entry_idx), m.days.get_indexer(days))
    tri = total_return_indices()["300"]
    source_hash = sha256(SOURCE)
    grids = {}
    archives = {}
    for arm in ARMS:
        seats = "Pool" if arm == "equal" else "Top10"
        grids[arm] = target_grid(m, scores, arm, seats)
        archives[arm] = ARCHIVE / seats / arm / "paper"
        ref = pd.read_csv(archives[arm] / "complete.csv").set_index("segment").loc[2025]
        digest = hashlib.sha256()
        for array in grids[arm]:
            digest.update(array.view("u1"))
        assert (source_hash, fn.source_digest, digest.hexdigest()) == (
            ref.signal_sha256, ref.kernel_sha256, ref.targets_sha256)

    books, daily_rows, trade_rows, archive_checks = [], [], [], {}
    for year in days.year.unique():
        window = days[days.year == year]
        start, end = window[0], window[-1]
        full_year = window.equals(m.days[m.days.year == year]) and start.month == 1 and end.month == 12
        ledgers = {}
        for arm in ARMS:
            daily, trace, error = run_book(m, fn, grids[arm], (start, end, end), 5, fees)
            assert daily.index.equals(window), (year, arm, daily.attrs)
            assert daily.planned.gt(0).sum() == len(daily) - 5
            if year == 2025:
                pd.testing.assert_frame_equal(daily, pd.read_parquet(archives[arm] / "daily_2025.parquet"),
                                              check_exact=True)
                pd.testing.assert_frame_equal(trace.reset_index(drop=True),
                                              pd.read_parquet(archives[arm] / "trades_2025.parquet"),
                                              check_exact=True)
                archive_checks[arm] = dict(daily_rows=len(daily), trade_rows=len(trace))
            if arm in ("state", "rolling"):
                detail = trace.assign(arm=arm, year=year, date=m.days.take(trace.day),
                                      instrument=m.symbols.take(trace.stock))
                trade_rows.append(detail.drop(columns=["day", "stock"]))
            daily_rows.append(daily.assign(arm=arm, year=year))
            ledgers[arm] = (daily, error)
        for arm, (daily, error) in ledgers.items():
            result = period(daily, start, end, ledgers["equal"][0], None, tri, end, m.days)
            np.testing.assert_allclose(result["net"], daily.nav.iloc[-1] - 1, rtol=0, atol=1e-14)
            previous = np.r_[1., daily.nav.to_numpy()[:-1]]
            assert np.isclose(np.prod(daily.nav / previous), 1 + result["net"])
            books.append(dict(year=year, full_year=full_year, arm=arm, start=start, end=end,
                              sessions=len(daily), entry_sessions=len(daily) - 5, net=result["net"],
                              max_drawdown=result["max_drawdown"], fees=result["fees"],
                              excess_equal=result["excess_equal"], index_start=result["index_start"],
                              index_end=result["index_end"], index_net=result["index_net"],
                              net_index_window=result["net_index_window"], excess_index=result["excess_index"],
                              final_positions=int(daily.positions.iloc[-1]), ledger_max_error=error))
    accounts = pd.DataFrame(books)
    accounts.to_csv(HERE / "accounts.csv", index=False)
    state = accounts.loc[accounts.arm.eq("state")].set_index("year")
    annual = state[["full_year", "start", "end", "sessions", "entry_sessions"]].copy()
    returns = accounts.pivot(index="year", columns="arm", values="net")
    annual = annual.join(returns[ARMS].add_suffix("_net"))
    annual["state_minus_rolling"] = returns["state"] - returns["rolling"]
    annual["state_minus_equal"] = returns["state"] - returns["equal"]
    drawdown = accounts.pivot(index="year", columns="arm", values="max_drawdown")
    annual = annual.join(drawdown[["state", "rolling"]].add_suffix("_max_drawdown"))
    annual.to_csv(HERE / "annual.csv")
    pd.concat(daily_rows).reset_index().to_parquet(HERE / "daily.parquet", compression="zstd", index=False)
    pd.concat(trade_rows, ignore_index=True).to_parquet(HERE / "trades.parquet", compression="zstd", index=False)
    months = registered_months(m.days, archives)
    products = ["annual.csv", "accounts.csv", "daily.parquet", "trades.parquet", "original_months_by_year.csv"]
    verification = dict(signal_sha256=source_hash, replay_kernel_sha256=fn.source_digest,
                        market_receipt_sha256=sha256(OUT / "account_summary/market_300.json"),
                        max_ledger_error=accounts.ledger_max_error.max(), accounts=len(accounts),
                        archive_2025_exact_daily_and_trades=archive_checks,
                        original_paired_months=months, outputs={p: sha256(HERE / p) for p in products})
    (HERE / "verification.json").write_text(json.dumps(verification, indent=2) + "\n")
    print(annual.to_string())


if __name__ == "__main__":
    main()

"""Check long and short rank tails of the frozen H5 scores without filtering picks on outcomes."""
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SIGNALS = ROOT / "outputs/signals/alpha101/h5"


def main():
    scores = pd.read_parquet(SIGNALS / "300.parquet")
    ic = pd.read_parquet(SIGNALS / "daily_diagnostics_300.parquet").query("arm == 'state'").set_index("signal_date")
    scores = scores.sort_values(["signal_date", "state", "instrument"], ascending=[True, False, False])
    by_day = scores.groupby("signal_date")
    rank = by_day.cumcount() + 1
    size = by_day.instrument.transform("size")
    daily = pd.DataFrame({"pool": by_day.h_label.mean(), "maturity": by_day.maturity.max()}).join(ic.rankic)
    daily["year"] = daily.index.year
    masks = {"top10": rank.le(10), "top_decile": rank.le(size // 10), "bottom10": rank.gt(size - 10)}
    # Diagnostic only: reproduce a population defined by the future return being observable.
    observed = scores.dropna(subset=["h_label"])
    observed_group = observed.groupby("signal_date")
    observed_rank = observed_group.cumcount() + 1
    observed_size = observed_group.instrument.transform("size")
    observed_masks = {"top10": observed_rank.le(10), "top_decile": observed_rank.le(observed_size // 10),
                      "bottom10": observed_rank.gt(observed_size - 10)}
    for name, mask in masks.items():
        chosen = scores.loc[mask].groupby("signal_date")
        daily[name] = (chosen.h_label.mean() - daily.pool) * 10000
        daily[name + "_selected"] = chosen.size()
        daily[name + "_observed"] = chosen.h_label.count()
        observed_mean = observed.loc[observed_masks[name]].groupby("signal_date").h_label.mean()
        daily[name + "_label_filtered"] = (observed_mean - daily.pool) * 10000
    assert daily.index.equals(ic.sort_index().index)
    assert np.isfinite(daily[list(masks)].loc[daily.maturity.notna()]).all().all()
    calendar = pd.read_csv(ROOT / "outputs/account_summary/calendar_300.csv", parse_dates=["date"])
    entry = by_day.entry_idx.first().map(calendar.set_index("day").date)
    annual_accounts = pd.read_csv(HERE.parent / "annual_reset_alpha101_h5/annual.csv",
                                  parse_dates=["start", "end"]).set_index("year")
    end = entry.dt.year.map(annual_accounts.end)
    # A comparison confined to trades with a full observed five-day term in the reset account.
    eligible = entry.ge(entry.dt.year.map(annual_accounts.start)) & daily.maturity.le(end)
    records = []
    for clock, frame in [("signal_year", daily), ("annual_entry_and_maturity", daily[eligible].assign(year=entry[eligible].dt.year))]:
        for year, group in frame.groupby("year"):
            row = dict(clock=clock, year=year, signal_days=len(group), measured_rankic_days=group.rankic.count(),
                       mean_rankic=group.rankic.mean())
            for name in masks:
                row[name + "_excess_bp"] = group[name].mean()
                row[name + "_selected"] = group[name + "_selected"].sum()
                row[name + "_missing_labels"] = (group[name + "_selected"] - group[name + "_observed"]).sum()
                row[name + "_label_filtered_excess_bp"] = group[name + "_label_filtered"].mean()
            records.append(row)
    pd.DataFrame(records).to_csv(HERE / "rank_tails.csv", index=False)


if __name__ == "__main__":
    main()

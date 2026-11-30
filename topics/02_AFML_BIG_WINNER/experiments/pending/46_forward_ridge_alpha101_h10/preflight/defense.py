"""Read-only EP46 revision-2 preflight. Check raw coverage, ranking support and archived basket seat counts."""

import json
from pathlib import Path

import pandas as pd


def main():
    pending = Path(__file__).resolve().parents[2]
    src = next(pending.glob("45_*/followup_r2/results"))
    panel = pd.read_parquet(src / "defensive_inputs.parquet")
    low = panel[panel.weak & panel.signal_date.dt.year.isin([2022, 2023])].copy()
    by_industry = low.groupby(["signal_date", "industry"])
    low["industry_n"] = by_industry.instrument.transform("size")
    low["quality_n"] = by_industry.quality.transform("count")
    # The published 'quality_rank' already includes the old ten-peer gate. Use raw quality.
    low["four_raw"] = low[["lowvol", "div_yield", "EP", "quality"]].notna().all(axis=1)
    low = low[low.beta.lt(0.7)]
    coverage = pd.read_csv(src / "defensive_coverage.csv", parse_dates=["signal_date"])
    out = {}
    for year, group in low.groupby(low.signal_date.dt.year):
        ref = coverage[coverage.weak & coverage.signal_date.dt.year.eq(year)]
        row = {
            "low_beta_stock_days": len(group),
            "proxy_four_raw": int(group.four_raw.sum()),
        }
        for k in (10, 5):
            ceiling = int(group.industry_n.ge(k).sum())
            assert ceiling == ref.loc[ref.eligible.ge(k), "low_beta"].sum()
            row[f"theoretical_ceiling_n{k}"] = ceiling
            row[f"proxy_rankable_n{k}"] = int(
                (group.four_raw & group.quality_n.ge(k)).sum()
            )
        assert row["low_beta_stock_days"] == ref.low_beta.sum()
        assert row["proxy_rankable_n10"] == ref.joint_low_beta.sum()
        out[str(year)] = row
    etf = next(pending.glob("42_*/events/results/etf"))
    ops = pd.read_parquet(etf / "opportunities.parquet").query(
        "group == 'nativeindustry'"
    )
    targets = pd.read_parquet(etf / "targets.parquet").query(
        "arm == 'nativeindustry_ridge'"
    )
    seats = targets.groupby("entry_idx").size().reindex(ops.entry_idx, fill_value=0)
    assert (seats.to_numpy() == ops["head"].to_numpy()).all()
    out["industry_basket"] = {
        "signal_days": len(ops),
        "zero_target_days": int(seats.eq(0).sum()),
        "target_stock_days": int(seats.sum()),
        "eligible_pool_stock_days": int(ops.pool.sum()),
        "eligible_basket_stock_days": int(ops.covered.sum()),
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()

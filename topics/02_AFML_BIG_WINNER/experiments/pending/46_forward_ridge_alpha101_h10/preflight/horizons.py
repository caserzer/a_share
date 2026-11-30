"""EP46 upstream-account and historical state-eligibility preflight."""

from pathlib import Path
import numpy as np
import pandas as pd

p = Path(__file__).resolve().parents[2]
ep44 = next(p.glob("44_*"))
four = pd.read_parquet(ep44 / "outputs/features/r78/states.parquet").iloc[:, :4]
z2 = (
    pd.read_parquet(next(p.glob("42_*/state/results/states.parquet")))
    .set_index("signal_date")
    .Z2
)
common = four.notna().all(axis=1) & z2.notna()
print(
    "native states first four, first Z2, first joint",
    four.dropna().index[0],
    z2.first_valid_index(),
    common[common].index.min(),
)
for h in (5, 10):
    src = ep44 / f"outputs/signals/alpha101/h{h}"
    di = pd.read_parquet(src / "daily_diagnostics_300.parquet")
    d = di[(di.arm == "state") & (di.signal_date.dt.year == 2025)]
    print(
        "H, 2025 state RankIC, n, interval",
        h,
        d.rankic.mean(),
        len(d),
        d.signal_date.min(),
        d.signal_date.max(),
    )
    valid = (
        pd.read_parquet(src / "daily_training_factor_ic.parquet").notna().any(axis=1)
    )
    d4 = four.notna().all(axis=1).reindex(valid.index) & valid
    both = common.reindex(valid.index) & valid
    minimum = both[both].index[0]
    print(
        "valid IC and four/joint:first, counts, # later missing Z2",
        d4[d4].index[0],
        minimum,
        d4.sum(),
        both.sum(),
        (d4 & ~both & (d4.index >= minimum)).sum(),
    )
    mcol = f"m{h}"
    mat = (
        pd.read_parquet(
            ep44 / "outputs/features/r78/300.parquet", columns=["signal_date", mcol]
        )
        .groupby("signal_date")[mcol]
        .first()
        .reindex(valid.index)
    )
    signals = di[di.arm == "state"].signal_date
    last60 = [valid.index[(mat.le(t) & valid).to_numpy()][-60:] for t in signals]
    print(
        "Scoring dates, historical current-Z2 missing, prior-60-Z2 missing windows",
        len(signals),
        z2.reindex(signals).isna().sum(),
        sum(z2.reindex(s).isna().any() for s in last60),
    )
annual = pd.read_csv(ep44 / "outputs/account_summary/annual.csv")
print(
    annual.query(
        "family=='alpha101' and pool=='300' and arm=='state' and fee_scheme=='project' and segment==2 and year>=2025 and ((signal_h==5 and hold==5 and seats=='Top10') or (signal_h==10 and hold==10 and seats=='D10'))"
    )[["signal_h", "year", "start", "end", "net", "index_net"]].to_string(index=False)
)
grid = pd.read_csv(ep44 / "extensions/attribution_review/execution_grid.csv")
print(
    grid.query("seats=='D10' and hold==10")[
        [
            "fee_scheme",
            "signal_h",
            "net_diff_vs_top10_h5_bp",
            "lower_95_bp",
            "upper_95_bp",
        ]
    ].to_string(index=False)
)

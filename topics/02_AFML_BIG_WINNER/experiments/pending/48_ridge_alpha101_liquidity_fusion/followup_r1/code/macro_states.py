from common48f import *
from base import E44


def build():
    keys = ["signal_date", "instrument"]
    u = pd.read_parquet(SEALED / "F0/universe.parquet", columns=keys)
    features = pd.read_parquet(E44 / "outputs/features/r78/300.parquet", columns=keys)
    # Both frozen scoring pipelines consume this eligible panel. Validate exact support.
    same = features[features.signal_date.isin(u.signal_date)]
    assert len(same) == len(u) == len(u.merge(same, validate="1:1"))
    money = pd.read_parquet(PRIVATE / "money.parquet")
    vol = (
        pd.read_parquet(PRIVATE / "qfq_close.parquet")
        .pct_change(fill_method=None)
        .rolling(20)
        .std()
    )
    i = DAYS.get_indexer(features.signal_date)
    j = money.columns.get_indexer(features.instrument)
    assert min(j) >= 0 and min(i) >= 0
    features["amount"] = money.to_numpy()[i, j]
    features["vol"] = vol.to_numpy()[i, j]
    features["amount"] = features.amount.where(features.amount > 0)
    g = (
        features.groupby("signal_date")
        .agg(amount=("amount", "mean"), disp=("vol", "median"))
        .reindex(DAYS)
    )
    trend = full_index().pct_change(60, fill_method=None)
    g["trend60"] = trend.reindex(DAYS)
    g["has_signal"] = g.index.isin(u.signal_date)
    for axis in ["amount", "disp"]:
        s = g[axis].dropna()
        g[axis + "_ratio"] = s / s.rolling(120).median()
        g[axis + "_state"] = [
            classify_macro_quadrant(t, r) if known else "UNKNOWN"
            for t, r, known in zip(g.trend60, g[axis + "_ratio"], g.has_signal)
        ]
        g[axis + "_reason"] = np.select(
            [~g.has_signal, g.trend60.isna(), g[axis + "_ratio"].isna()],
            ["missing_frozen_signal", "trend_warmup", "axis_or_warmup_missing"],
            default="",
        )
    g["execution_i"] = np.arange(len(g)) + 1
    save(g.rename_axis("signal_date").reset_index(), "R1_1/state_history.parquet")
    return g.set_index("execution_i")


if __name__ == "__main__":
    build()

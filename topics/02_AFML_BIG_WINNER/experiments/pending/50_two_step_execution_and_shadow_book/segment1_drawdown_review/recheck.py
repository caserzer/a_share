"""Post-registration comparison of segment-one absolute drawdowns using frozen daily ledgers."""

from pathlib import Path
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "execution_r1/code"))
from stats50 import OUT, EP48, EP49, full_index  # noqa: E402


def ledger(path):
    d = pd.read_parquet(path / "daily.parquet")
    return d.set_index(pd.to_datetime(d.date), verify_integrity=True)


anchor = ledger(EP49 / "execution_r1/results/books/M2_liq/20000000/1")
assert len(anchor) == 1001
grid = anchor.index[:-1]
initial_day = grid[0] - pd.Timedelta(days=1)
books = {}


def add(name, nav, capital):
    assert grid[0] in nav.index
    levels = nav.loc[grid].astype(float) / capital
    assert levels.notna().all() and len(levels) == 1000
    books[name] = pd.concat([pd.Series([1.0], index=[initial_day]), levels])


reference = "EP49_20m_M2_liq"
add(reference, anchor.nav, 20_000_000)
main = []
legs = pd.read_parquet(
    EP48 / "followup_r1/results/books/M2_liq/20000000/1/leg_daily.parquet"
)
legbook = {reference: legs.pivot(index="i", columns="leg", values="nav")}
for cap, spec, count, ridge in [
    (2000000, "C2_sub", 5, 2),
    (5000000, "C5_scaled_nosub", 2, 5),
]:
    for clock in ("raw_open", "D_close", "D_nextopen"):
        for phase in range(count):
            name = f"{cap}_{clock}_p{phase}"
            path = OUT / f"arms/{cap}_{spec}_{clock}_{phase}_1_base"
            day = ledger(path)
            pd.testing.assert_index_equal(day.index, anchor.index)
            add(name, day.nav, cap)
            if phase == 0:
                main.append(name)
                g = pd.read_parquet(path / "sleeves.parquet")
                legbook[name] = g.assign(
                    leg=np.where(g.p < ridge, "ridge", "h5"),
                    nav=g.cash + g.earmark + g.receivable + g.stock_value,
                ).pivot_table(index="i", columns="leg", values="nav", aggfunc="sum")
for name, nav in [
    ("P2_knn_band", ledger(EP48 / "followup_r1/results/R1_2/M2_liq_band").nav),
    ("P2_knn_drift", ledger(EP48 / "followup_r1/results/R1_2/M2_liq_drift").nav),
]:
    add(name, nav, 20_000_000)
static = pd.read_parquet(OUT / "P2/static_band_daily.parquet")
add("P2_static_band", static.set_index(pd.to_datetime(static.date)).nav, 20_000_000)
bench = full_index().loc[grid]
rows = []
for name, level in books.items():
    underwater = level / level.cummax() - 1
    trough = underwater.idxmin()
    peak = level.loc[:trough].idxmax()
    restored = level.loc[trough:][level.loc[trough:] >= level.loc[peak]]
    rows.append(
        dict(
            book=name,
            mdd_pct=100 * underwater.min(),
            peak=str(peak.date()),
            trough=str(trough.date()),
            recovery=str(restored.index[0].date()) if len(restored) else None,
            anchor_same_dates_pct=100
            * (books[reference][trough] / books[reference][peak] - 1),
            benchmark_same_dates_pct=100 * (bench[trough] / bench[peak] - 1),
        )
    )
result = pd.DataFrame(rows).set_index("book")
result["extra_depth_pp"] = result.at[reference, "mdd_pct"] - result.mdd_pct
result.to_csv(HERE / "drawdowns.csv")
p, t = (
    anchor.loc[result.at[reference, "peak"], "i"],
    anchor.loc[result.at[reference, "trough"], "i"],
)
parts = []
for key, g in legbook.items():
    diff = 100 * (g.loc[t] - g.loc[p]) / g.loc[p].sum()
    x = books[key]
    np.testing.assert_allclose(
        diff.sum(),
        100 * (x[result.at[reference, "trough"]] / x[result.at[reference, "peak"]] - 1),
        atol=1e-8,
    )
    parts.append(
        dict(book=key, ridge_pp=diff.ridge, h5_pp=diff.h5, total_pct=diff.sum())
    )
pd.DataFrame(parts).to_csv(HERE / "common_window_attribution.csv", index=False)

# Exploratory paired moving blocks. Keep identical sampled sessions across all accounts.
rets = (
    np.log(pd.DataFrame({k: books[k] for k in [reference] + main}))
    .diff()
    .iloc[1:]
    .to_numpy()
)
N = len(rets)
intervals = []
for length in (20, 60, 120):
    rng = np.random.default_rng(4601)
    batches = []
    for _ in range(100):
        starts = rng.integers(0, N - length + 1, size=(100, (N + length - 1) // length))
        idx = (starts[:, :, None] + np.arange(length)).reshape(100, -1)[:, :N]
        logs = np.cumsum(rets[idx], axis=1)
        peaks = np.maximum.accumulate(np.maximum(logs, 0), axis=1)
        depths = -100 * np.expm1((logs - peaks).min(axis=1))
        batches.append(depths[:, 1:] - depths[:, :1])
    bounds = np.quantile(np.concatenate(batches), [0.025, 0.975], axis=0)
    for k, lo, hi in zip(main, *bounds):
        intervals.append(
            dict(
                book=k,
                block_days=length,
                draws=10000,
                extra_depth_pp=result.at[k, "extra_depth_pp"],
                lo_pp=lo,
                hi_pp=hi,
            )
        )
pd.DataFrame(intervals).to_csv(HERE / "paired_block_intervals.csv", index=False)


fig, axes = plt.subplots(
    2, 1, figsize=(9, 6), sharex=True, sharey=True, layout="constrained"
)
for cap, ax in zip((2000000, 5000000), axes):
    curves = [
        (reference, "EP49 CNY 20m", "#222222", "--"),
        (f"{cap}_raw_open_p0", "Same open", "#2e6798", "-"),
        (f"{cap}_D_close_p0", "Buy at close", "#b76334", "-"),
        (f"{cap}_D_nextopen_p0", "Buy at next open", "#29806e", "-"),
    ]
    for key, label, color, style in curves:
        level = books[key]
        dd = (100 * (level / level.cummax() - 1)).loc[grid]
        ax.plot(dd.index, dd, color=color, ls=style, lw=1.2, label=label)
    ax.axvline(pd.Timestamp("2022-04-26"), ls=":", lw=0.8, color="#666666")
    ax.set(ylabel="Drawdown (%)", title=f"EP50 CNY {cap // 1000000}m | phase 0")
    ax.grid(axis="y", alpha=0.2)
axes[0].legend(ncol=4, fontsize=9, loc="lower left")
fig.suptitle("Segment 1 | Drawdown from each account's running peak")
fig.savefig(HERE / "drawdowns.png", dpi=160)
plt.close(fig)

"""Main-arm ablations and daily continuous NAV, using only execution outputs."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import pandas as pd
from inputs49 import OUT, RUN


def draw():
    accounts = pd.read_csv(OUT / "accounts.csv")
    fig, axes = plt.subplots(2, 2, figsize=(11, 6.8), layout="constrained")
    for col, (cap, arch) in enumerate([(2000000, "C2"), (5000000, "C5")]):
        ax = axes[0, col]
        labels = ["M2_liq", "raw", "sub", "sealed", "full"]
        arms = ["M2_liq"] + [arch + "_" + v for v in labels[1:]]
        for seg, clr in [(1, "#22599c"), (2, "#a5501f")]:
            a = accounts.query(
                "capital==@cap and phase==0 and variant=='base' and segment==@seg"
            ).set_index("arm")
            ax.plot(
                labels,
                a.loc[arms, "fill"],
                "o-",
                lw=2,
                color=clr,
                label=f"Segment {seg}",
            )
        ax.axhline(0.9, color="#777", ls="--", lw=1, label="90% gate")
        ax.set_title(f"CNY {cap / 1e6:.0f}m  ·  {arch}", loc="left", weight="bold")
        ax.set_ylim(0.33, 1.01)
        ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.set_ylabel("Matched / total planned turnover")
        ax.legend(frameon=False, fontsize=8, ncol=3, loc="lower left")
        ax = axes[1, col]
        for v, color, sty in [("band", "#d48b4b", "-"), ("drift", "#164f75", "--")]:
            d = pd.read_parquet(
                OUT / "arms" / (arch + "_full") / str(cap) / v / "0/0/daily.parquet"
            )
            ax.plot(
                pd.to_datetime(d.date),
                d.nav / cap,
                label=v,
                color=color,
                ls=sty,
                lw=1.25,
            )
        ax.axvline(pd.Timestamp("2025-03-03"), lw=0.9, color="#666", ls=":")
        ax.set_ylabel("Continuous NAV / initial capital")
        ax.legend(frameon=False, ncol=2, loc="upper left")
    for ax in axes.ravel():
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.18)
    fig.savefig(RUN / "execution_curves.png", dpi=170)
    plt.close(fig)


if __name__ == "__main__":
    draw()

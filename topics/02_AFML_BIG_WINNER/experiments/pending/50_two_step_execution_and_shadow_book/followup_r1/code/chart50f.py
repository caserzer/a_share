"""Render registered ordinary-close MDD and comparable capital paths."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
from matplotlib.dates import YearLocator, DateFormatter
from runtime50f import OUT, pd, np


def run():
    daily = pd.read_parquet(OUT / "daily_accounts.parquet")
    daily.date = pd.to_datetime(daily.date)
    plt.rcParams.update(
        {
            "font.family": "Noto Sans CJK JP",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "font.size": 10,
        }
    )
    fig, axes = plt.subplots(
        2,
        2,
        figsize=(12, 6.8),
        sharex=True,
        sharey="row",
        gridspec_kw={"height_ratios": [1.65, 1]},
    )
    for col, mode in enumerate(("drift", "band")):
        for book, label, color, ls, width in [
            (f"C_2step_proxy_{mode}_0_base", "收盘两步 · 相位 0", "#176E72", "-", 1.65),
            (f"C_2step_proxy_{mode}_1_base", "收盘两步 · 相位 1", "#589FA0", "--", 0.9),
            (
                f"C_2step_strict_{mode}_0_base",
                "开盘预冻结 · 相位 0",
                "#B95D31",
                "-",
                1.1,
            ),
            (f"M2_liq_5000000_{mode}", "500 万父账", "#675A96", "-", 1.15),
            (f"S20_knn_{mode}", "2,000 万父账", "#454D55", ":", 1.15),
        ]:
            g = daily.loc[daily.book.eq(book)].sort_values("date")
            nav = g.nav / g.capital
            axes[0, col].plot(g.date, nav, label=label, color=color, ls=ls, lw=width)
            axes[0, col].scatter(
                g.date.iloc[-1], nav.iloc[-1], s=12, color=color, zorder=4
            )
            ordinary = nav.iloc[:-1]
            dd = ordinary / np.maximum.accumulate(np.r_[1.0, ordinary])[1:] - 1
            axes[1, col].plot(g.date.iloc[:-1], dd, color=color, ls=ls, lw=width)
        axes[0, col].set_title(
            "自然漂移" if col == 0 else "65%–75% 带宽", loc="left", fontweight="bold"
        )
        for ax in axes[:, col]:
            ax.grid(axis="y", alpha=0.18)
            ax.xaxis.set_major_locator(YearLocator())
            ax.xaxis.set_major_formatter(DateFormatter("%Y"))
        axes[1, col].yaxis.set_major_formatter(PercentFormatter(1))
    axes[0, 0].set_ylabel("净值（期初 = 1）")
    axes[1, 0].set_ylabel("距历史峰值")
    fig.suptitle(
        "EP50  |  500 万元两步执行的连续净值与回撤",
        x=0.068,
        y=0.98,
        ha="left",
        fontsize=16,
        fontweight="bold",
    )
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="upper left",
        bbox_to_anchor=(0.058, 0.934),
        ncol=5,
        frameon=False,
        fontsize=9,
    )
    fig.subplots_adjust(
        left=0.07, right=0.985, top=0.82, bottom=0.105, hspace=0.17, wspace=0.12
    )
    fig.text(
        0.07,
        0.029,
        "各账按自身期初本金归一化。上图末点按 2026-10-12 开盘估值，下图截至 2026-10-09 收盘。",
        fontsize=9,
        color="#4a5055",
    )
    fig.savefig(OUT / "primary_equity_drawdown.png", dpi=160, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    run()

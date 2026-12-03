"""Registered net-return/risk surfaces and terminal-aware equity paths."""

from diagnostics51 import *
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter


def run():
    dest = RUN / "figures"
    dest.mkdir(exist_ok=True)
    plt.rcParams.update(
        {
            "font.family": "Noto Sans CJK JP",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "font.size": 10,
        }
    )
    table = pd.read_parquet(OUT / "grid_metrics.parquet")
    p = table[table.policy != "drift"]
    for col, title, palette in [
        ("net", "全期费后累计收益", "viridis"),
        ("full_depth", "全期最大回撤", "magma_r"),
    ]:
        fig, axes = plt.subplots(
            2, 2, figsize=(10, 8), sharex=True, sharey=True, layout="constrained"
        )
        for ph in (0, 1):
            for j, (mode, label) in enumerate(
                [("fixed", "固定"), ("adaptive", "周度自动")]
            ):
                ax = axes[ph, j]
                z = p[(p.phase == ph) & (p.policy == mode)].pivot(
                    index="target_pct", columns="base_width_pp", values=col
                )
                im = ax.imshow(
                    z,
                    origin="lower",
                    aspect="auto",
                    extent=[-0.5, 50.5, -0.5, 50.5],
                    interpolation="nearest",
                    vmin=p[col].min(),
                    vmax=p[col].max(),
                    cmap=palette,
                )
                ax.scatter(5, 30, s=42, marker="o", facecolor="none", edgecolor="white")
                ax.set_title(f"相位 {ph} · {label}带宽")
                if j == 0:
                    ax.set_ylabel("H5 目标仓位（%）")
                if ph == 1:
                    ax.set_xlabel("基础半宽（百分点）")
        fig.colorbar(im, ax=axes, shrink=0.8, format=PercentFormatter(1))
        fig.suptitle(title + "  |  500 万元账户，白圈为登记的 30/5")
        fig.savefig(dest / (col + "_heatmap.png"), dpi=155)
        plt.close(fig)
    parentbook = parent_daily().nav
    equity = {}
    fig, axes = plt.subplots(
        2, 2, figsize=(13, 7.5), sharex=True, sharey="row", layout="constrained"
    )
    for ph in (0, 1):
        r = band.DiagnosticArm("C_2step_proxy", 5, "15", ph, "R500")
        mix = r._replace(budget="R350_H150")
        lines = [
            ("纯 Ridge", account(diagkey(r, False)).nav, "#3347a2", "-"),
            ("70/30 自然漂移", account(diagkey(mix, False)).nav, "#16786b", "-"),
            ("70/30 昨收限仓", account(diagkey(mix, True)).nav, "#734a86", "-"),
            (
                "30/5 固定",
                account(gridkey(band.GridArm(ph, 30, "fixed", 5))).nav,
                "#b66e29",
                "--",
            ),
            (
                "30/5 自动",
                account(gridkey(band.GridArm(ph, 30, "adaptive", 5))).nav,
                "#942f39",
                ":",
            ),
            ("500 万元父账", parentbook, "#4b5255", "-"),
        ]
        ax, dd = axes[:, ph]
        for label, nav, color, ls in lines:
            z = nav.copy()
            z.index = z.index + pd.Timedelta(hours=15)
            z.index = z.index[:-1].append(
                pd.DatetimeIndex([nav.index[-1] + pd.Timedelta(hours=9, minutes=30)])
            )
            z = pd.concat(
                [
                    pd.Series(
                        [CAP], index=[nav.index[0] + pd.Timedelta(hours=9, minutes=30)]
                    ),
                    z,
                ]
            )
            equity[f"p{ph}_{label}"] = z
            ax.plot(z.index, z / 1e6, color=color, ls=ls, lw=1.3, label=label)
            dd.plot(z.index, z / z.cummax() - 1, color=color, ls=ls, lw=1.1)
        ax.set_title(f"相位 {ph}")
        dd.yaxis.set_major_formatter(PercentFormatter(1))
        ax.legend(ncol=2, fontsize=8)
        ax.grid(alpha=0.15)
        dd.grid(alpha=0.15)
    axes[0, 0].set_ylabel("账户净值（百万元）")
    axes[1, 0].set_ylabel("距历史前高")
    fig.suptitle("500 万元账户逐日净值与回撤 · 2021-01 至 2026-10")
    fig.savefig(dest / "equity_drawdown.png", dpi=155)
    plt.close(fig)
    pd.DataFrame(equity).to_parquet(OUT / "equity_curves.parquet")


if __name__ == "__main__":
    run()

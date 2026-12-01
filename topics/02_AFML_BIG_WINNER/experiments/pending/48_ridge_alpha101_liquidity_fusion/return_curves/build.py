"""Compute EP48 actual-account and matched-close curves using the frozen segment books."""

from pathlib import Path
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib import font_manager, ticker
import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent
EP = OUT.parent
RESULT = EP / "execution_r2/results"
PERIODS = {"all": "全期拼接", "seg1": "第一段", "seg2": "第二段"}
CORE = ["B", "M2", "M2_liq", "A", "B_lin"]
COLORS = {
    "B": "#00776c",
    "M2": "#bd5319",
    "A": "#235a9c",
    "B_lin": "#695393",
    "M2_liq": "#a32f57",
    "B_unfilt": "#286baf",
    "B_exit5": "#96630c",
    "H5_T10": "#725b99",
    "S1_low_only": "#695393",
    "S1_adv_two_thirds": "#2d74a4",
    "M2_liq_strict_top10_cash": "#94702f",
}


def account_curve(values):
    frame = pd.DataFrame({"wealth": values})
    frame["drawdown"] = values / values.cummax() - 1
    return frame


def matched_curve(values):
    frame = values.copy()
    frame["excess_pp"] = frame.strategy - frame.benchmark
    frame["relative_wealth"] = frame.strategy / frame.benchmark
    frame["relative_drawdown"] = (
        frame.relative_wealth / frame.relative_wealth.cummax() - 1
    )
    return frame


def trough(frame, wealth, dd):
    # First occurrence ensures a peak never follows its associated trough.
    low = frame[dd].idxmin()
    high = frame.loc[:low, wealth].idxmax()
    return float(frame.at[low, dd]), high, low


def load_curves():
    risk = pd.read_parquet(RESULT / "risk_daily.parquet")
    checks = pd.read_csv(RESULT / "accounts.csv").set_index(
        ["capital", "arm", "segment"]
    )
    risk_checks = pd.read_csv(RESULT / "risk.csv").set_index(
        ["capital", "arm", "segment"]
    )
    idxfile = next(EP.parent.glob("36_*/private/net_excess_20261116/H00300.CSI.json"))
    source = json.loads(idxfile.read_text())["data"]
    index = pd.DataFrame(source["items"], columns=source["fields"])
    index = index.set_index(pd.to_datetime(index.trade_date))
    curves, rows = {}, []
    for (cap, arm), group in risk.groupby(["capital", "arm"]):
        segment_nav, segment_close = [], []
        for seg, part in group.groupby("segment"):
            ref = checks.loc[(cap, arm, seg)]
            raw = pd.read_parquet(RESULT / f"books/{arm}/{cap}/{seg}/daily.parquet")
            dates = pd.DatetimeIndex(raw.date)
            assert (
                dates.is_monotonic_increasing
                and dates.is_unique
                and len(raw) == ref.days
            )
            assert index.reindex(dates[[0, -1]]).open.isna().all()
            # Each account begins from cash at the opening and ends at a liquidation-open valuation.
            times = [
                dates[0] + pd.Timedelta("9h30m"),
                *(dates[:-1] + pd.Timedelta("15h")),
                dates[-1] + pd.Timedelta("9h30m"),
            ]
            actual = pd.Series(np.r_[1.0, raw.nav.to_numpy() / cap], index=times)
            ordinary = part.set_index("date").sort_index()
            np.testing.assert_array_equal(ordinary.index, dates[:-1])
            np.testing.assert_array_equal(ordinary.nav, raw.nav.iloc[:-1])
            np.testing.assert_array_equal(
                ordinary["index"], index.close.reindex(ordinary.index)
            )
            close = ordinary[["nav", "index"]].set_axis(
                ["strategy", "benchmark"], axis=1
            )
            close = close.div(close.iloc[0])
            close.index = close.index + pd.Timedelta("15h")
            assert np.isfinite(close).all().all() and (close > 0).all().all()
            segment_nav.append(actual)
            segment_close.append(close)
            curves[cap, arm, f"seg{seg}"] = account_curve(actual), matched_curve(close)
            np.testing.assert_allclose(actual.iloc[-1] - 1, ref.net, atol=1e-12, rtol=0)
            np.testing.assert_allclose(
                curves[cap, arm, f"seg{seg}"][1].relative_drawdown.min(),
                risk_checks.loc[(cap, arm, str(seg))].relative_MDD,
                atol=1e-12,
                rtol=0,
            )
        n1, n2 = segment_nav
        c1, c2 = segment_close
        assert n1.index[-1] == n2.index[0] and c1.index[-1] < c2.index[0]
        full = pd.concat([n1, n1.iloc[-1] * n2.iloc[1:]])
        paired = pd.concat([c1, c2.mul(c1.iloc[-1])])
        curves[cap, arm, "all"] = account_curve(full), matched_curve(paired)
        for period in PERIODS:
            acct, market = curves[cap, arm, period]
            dd, peak, low = trough(acct, "wealth", "drawdown")
            rdd, rpeak, rlow = trough(market, "relative_wealth", "relative_drawdown")
            rows.append(
                dict(
                    capital=cap,
                    arm=arm,
                    period=period,
                    start=acct.index[0],
                    end=acct.index[-1],
                    net=acct.wealth.iloc[-1] - 1,
                    mdd=dd,
                    peak=peak,
                    trough=low,
                    close_start=market.index[0],
                    close_end=market.index[-1],
                    matched_net=market.strategy.iloc[-1] - 1,
                    benchmark=market.benchmark.iloc[-1] - 1,
                    excess_pp=market.excess_pp.iloc[-1],
                    relative_net=market.relative_wealth.iloc[-1] - 1,
                    relative_mdd=rdd,
                    relative_peak=rpeak,
                    relative_trough=rlow,
                )
            )
    summary = pd.DataFrame(rows)
    assert len(summary) == 87 and len(curves) == 87
    summary.to_csv(OUT / "summary.csv", index=False)
    for i, name in enumerate(["account", "matched_close"]):
        pd.concat(
            [
                pair[i]
                .rename_axis("time")
                .reset_index()
                .assign(capital=cap, arm=arm, period=period)
                for (cap, arm, period), pair in curves.items()
            ],
            ignore_index=True,
        ).to_parquet(OUT / f"{name}_curves.parquet", index=False)
    return curves, summary


def plot(curves, cap, arms, name, title):
    fig, axes = plt.subplots(4, 3, figsize=(16, 11), sharex="col", sharey="row")
    fig.subplots_adjust(
        left=0.07, right=0.988, bottom=0.085, top=0.85, wspace=0.13, hspace=0.13
    )
    for col, (period, label) in enumerate(PERIODS.items()):
        for arm in arms:
            acct, market = curves[cap, arm, period]
            values = [
                acct.wealth - 1,
                market.excess_pp,
                acct.drawdown,
                market.relative_drawdown,
            ]
            for row, y in enumerate(values):
                axes[row, col].plot(
                    y.index,
                    y * 100,
                    color=COLORS[arm],
                    label=arm,
                    lw=1.65 if arm == "B" else 1.05,
                    alpha=0.96,
                )
        axes[0, col].plot(
            market.index,
            100 * (market.benchmark - 1),
            color="#50545b",
            linestyle=":",
            linewidth=1.6,
            label="沪深300全收益（共同收盘）",
        )
        axes[0, col].set_title(label, fontsize=14, pad=10)
        for ax in axes[:, col]:
            ax.axhline(0, color="0.49", lw=0.6)
            ax.grid(axis="y", color="#dfe3e7", lw=0.6)
            ax.spines[["top", "right"]].set_visible(False)
            ax.yaxis.set_major_locator(ticker.MaxNLocator(5))
            if period == "all":
                ax.axvline(pd.Timestamp("2025-03-03"), color="0.4", ls="--", lw=0.8)
        locator = mdates.AutoDateLocator(minticks=3, maxticks=5)
        axes[-1, col].xaxis.set_major_locator(locator)
        axes[-1, col].xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
    for ax, label in zip(
        axes[:, 0],
        [
            "费后累计收益（%）",
            "累计超额（百分点）",
            "账户回撤（%）",
            "相对净值回撤（%）",
        ],
    ):
        ax.set_ylabel(label)
    fig.suptitle(f"EP48  ·  {cap // 10000:,} 万元  ·  {title}", fontsize=20, y=0.98)
    fig.legend(
        *axes[0, 0].get_legend_handles_labels(),
        loc="upper center",
        bbox_to_anchor=(0.5, 0.945),
        ncol=len(arms) + 1,
        frameon=False,
        handlelength=2.5,
    )
    fig.text(
        0.07,
        0.018,
        "全期图的竖虚线为两段独立账户的衔接日。账户收益含段末开盘估值；超额与相对回撤采用段内共同收盘。",
        fontsize=10,
    )
    fig.savefig(OUT / f"{name}.png", dpi=135)
    plt.close(fig)


def report(summary, plots):
    lines = [
        "# EP48 全期与分期费后收益、超额和最大回撤",
        "",
        "主表采用登记主本金 2,000 万元。每段从现金独立起账，第一段为 2021-01-11 至 2025-03-03，第二段为 2025-03-03 至 2026-10-12。全期将两段单位净值连乘；各段仍按原本金交易，断点不转移持仓，也不按第一段盈亏重算第二段整手成交。",
        "",
        "账户净收益从期初本金计至段末开盘估值。绝对 MDD 用这条含起点的费后净值计算。基准为沪深 300 全收益指数（H00300.CSI），四个分段起止端点的开盘指数均缺失。超额采用段内首尾共同收盘的策略累计收益减指数累计收益，单位为百分点；相对 MDD 则用两者的净值比计算。全期策略与指数的共同收盘收益各自在段内复利后相乘，略过断点两个收盘之间的变动。全期回撤沿拼接曲线保留历史高点。",
        "",
    ]
    for period, name in PERIODS.items():
        sub = summary[
            (summary.period == period) & (summary.capital == 20000000)
        ].set_index("arm")
        lines += [
            f"## {name}",
            "",
            f"共同收盘区间的基准收益为 **{sub.benchmark.iloc[0]:+.2%}**。",
            "",
            "| 账户 | 费后净收益 | 共同收盘策略收益 | 超额（百分点） | 绝对 MDD | 相对 MDD |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for arm in [
            *CORE,
            "H5_T10",
            "B_unfilt",
            "B_exit5",
            "S1_low_only",
            "S1_adv_two_thirds",
            "M2_liq_strict_top10_cash",
        ]:
            x = sub.loc[arm]
            lines.append(
                f"| {arm} | {x.net:+.2%} | {x.matched_net:+.2%} | {100 * x.excess_pp:+.2f} | {x.mdd:.2%} | {x.relative_mdd:.2%} |"
            )
        lines += [""]
    lines += ["## 收益、超额和回撤曲线", ""]
    for name, label in plots:
        lines.append(f"- [{label}]({name}.png)")
    lines += [
        "",
        "[29 组配置的全期及分期汇总，含回撤峰谷时间](summary.csv) · [逐日账户净值和回撤](account_curves.parquet) · [逐日共同收盘策略、指数、超额与相对回撤](matched_close_curves.parquet) · [计算脚本](build.py) · [原执行报告](../execution_r2/REPORT.md)",
        "",
        "明细表的收益和回撤字段以小数保存；excess_pp 乘 100 后为百分点。共同收盘区间分别为 2021-01-11 至 2025-02-28、2025-03-03 至 2026-10-09。全期收盘比较与包含清算端点的账户列使用不同起止估值。",
    ]
    (OUT / "REPORT.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    curves, summary = load_curves()
    font = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
    if font.exists():
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=font).get_name()
    plots = []
    for cap in [20000000, 10000000, 5000000, 2000000]:
        name = f"core_{cap // 10000}w"
        plot(curves, cap, CORE, name, "主要账户")
        plots.append(
            (name, f"{cap // 10000:,} 万元 · 主要账户 B、M2、M2_liq、A、B_lin")
        )
    plot(
        curves,
        20000000,
        ["B", "B_unfilt", "B_exit5", "H5_T10"],
        "mechanisms",
        "选股与半程接力",
    )
    plots.append(("mechanisms", "2,000 万元 · 无过滤、半程接力与 H5 单腿"))
    for cap in [20000000, 5000000]:
        for name, arms, title in [
            ("liquidity", ["B", "S1_low_only", "S1_adv_two_thirds"], "单账流动性过滤"),
            ("satellite", ["M2", "M2_liq", "M2_liq_strict_top10_cash"], "双腿卫星过滤"),
        ]:
            key = f"{name}_{cap // 10000}w"
            plot(curves, cap, arms, key, title)
            plots.append((key, f"{cap // 10000:,} 万元 · {title}"))
    report(summary, plots)

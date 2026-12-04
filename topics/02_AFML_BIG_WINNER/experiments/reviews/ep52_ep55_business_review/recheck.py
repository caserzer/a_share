"""Cross-episode audit, equity/MDD curve plotting, and Calmar benchmark for EP52-EP55 business review.

Verifies the sealed deliveries of EP52, EP53, and EP54, reconstructs daily equity
and underwater drawdown paths for all representative methods, checks exact parity
against official `account_metrics.csv` (including both-phase Calmar ratios), and
generates all four diagnostic/decision figures when `--figure` is passed.

Run from the repository root:
    topics/02_AFML_BIG_WINNER/.venv/bin/python -B topics/02_AFML_BIG_WINNER/experiments/reviews/ep52_ep55_business_review/recheck.py --figure
"""

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
PENDING = HERE.parents[1] / "pending"
EP52 = PENDING / "52_spot_drawdown_controls"
EP53 = PENDING / "53_spot_defense_and_cash_allocation"
EP54 = PENDING / "54_dynamic_reserve_and_h5_attribution"
CAPITAL = 5_000_000.0

EP53_NEW = [
    "R5_CASH", "R5_BOND", "R5_MIX",
    "R10_CASH", "R10_BOND", "R10_MIX",
    "R10_FULL", "P_LEG", "P_SLEEVE",
]

FOCUS_METHODS = [
    # 1. Full-equity schedule & corridor evolution
    ("Full-Equity Base", "C00", "五袖自然漂移"),
    ("Full-Equity Base", "C01", "五袖+30/5走廊"),
    ("Full-Equity Base", "S01", "十袖每日轮换漂移"),
    ("Full-Equity Base", "R10_FULL", "十袖+30/5走廊(进取档)"),
    # 2. Static ring-fenced defense ladder
    ("Static Defense", "C04", "五袖漂移+20%零息现金"),
    ("Static Defense", "C05", "五袖漂移+30%零息现金"),
    ("Static Defense", "F01", "五袖漂移+20%国债ETF"),
    ("Static Defense", "F02", "五袖漂移+20%黄金ETF"),
    ("Static Defense", "F04", "五袖漂移+20%国债黄金"),
    ("Static Defense", "R5_CASH", "五袖走廊+20%零息现金"),
    ("Static Defense", "R5_BOND", "五袖走廊+20%国债ETF"),
    ("Static Defense", "R5_MIX", "五袖走廊+20%国债黄金"),
    ("Static Defense", "R10_CASH", "十袖走廊+20%零息现金"),
    ("Static Defense", "R10_BOND", "十袖走廊+20%国债ETF(稳健档)"),
    ("Static Defense", "R10_MIX", "十袖走廊+20%国债黄金(均衡档)"),
    # 3. Traditional exposure cuts, watermarks & stock veto
    ("Exposure Cut & Veto", "C02", "父账昨收仓位上限"),
    ("Exposure Cut & Veto", "K088", "固定88%市值上限"),
    ("Exposure Cut & Veto", "V13", "指数20日对称波动缩买"),
    ("Exposure Cut & Veto", "VD", "指数20日半波动缩买"),
    ("Exposure Cut & Veto", "W12", "120日滚动净值水线"),
    ("Exposure Cut & Veto", "B02", "持仓Beta与行业压力预算"),
    ("Exposure Cut & Veto", "G01", "个股高波/急跌否决空席"),
    # 4. Five-sleeve dynamic cash reserve family
    ("R5 Dynamic Reserve", "P00", "原跨腿活动袖回款"),
    ("R5 Dynamic Reserve", "P_LEG", "回原出资腿整笔领取"),
    ("R5 Dynamic Reserve", "P_SLEEVE", "两腿按五袖分摊锁定"),
    ("R5 Dynamic Reserve", "H5_SPLIT", "仅H5分袖领取"),
    ("R5 Dynamic Reserve", "RIDGE_SPLIT", "仅Ridge分袖领取"),
    ("R5 Dynamic Reserve", "CAP125", "1.25倍单袖上限顺延"),
    ("R5 Dynamic Reserve", "DELAY3", "整笔锁定推迟3日"),
    ("R5 Dynamic Reserve", "SEMI20", "下行半波动储备信号"),
    ("R5 Dynamic Reserve", "POSTSALE", "到期卖后截留补款"),
    ("R5 Dynamic Reserve", "DONOR_MEAN", "仅超均值肥袖出资"),
    ("R5 Dynamic Reserve", "INTRA_BAND", "五袖同腿高低袖调拨"),
    # 5. Ten-sleeve dynamic reserve & ETF family
    ("R10 Dynamic Reserve", "TEN_DRIFT", "十袖原样迁移储备"),
    ("R10 Dynamic Reserve", "TEN_CORRIDOR", "十袖+走廊现金储备"),
    ("R10 Dynamic Reserve", "TEN_CAP", "十袖走廊+1.25倍限额"),
    ("R10 Dynamic Reserve", "TEN_INTRA", "十袖走廊+同腿调拨"),
    ("R10 Dynamic Reserve", "TEN_DONOR", "十袖走廊+仅肥袖出资"),
    ("R10 Dynamic Reserve", "TEN_SEMI", "十袖走廊+半波动信号"),
    ("R10 Dynamic Reserve", "TEN_BOND", "十袖动态国债ETF"),
    ("R10 Dynamic Reserve", "TEN_CREDIT", "十袖动态短融ETF"),
    ("R10 Dynamic Reserve", "TEN_CAP_BOND", "十袖限额+动态国债ETF"),
]


def verify_all_deliveries() -> None:
    py = HERE.parents[2] / ".venv/bin/python"
    checks = [
        (EP52 / "execution_r1", ["sha256sum", "--quiet", "--check", "delivery.sha256"], "EP52 delivery"),
        (EP53 / "execution_r1", ["sha256sum", "--quiet", "--check", "delivery.sha256"], "EP53 delivery"),
        (EP54, [str(py), "-B", "execution_r1/code/verify_delivery.py"], "EP54 delivery & prefix parity"),
    ]
    for cwd, cmd, label in checks:
        subprocess.run(cmd, cwd=cwd, check=True)
        print(f"[PASS] Verified {label}")


def load_unified_historical() -> pd.DataFrame:
    m52 = pd.read_csv(EP52 / "execution_r1/results/account_metrics.csv")
    m52["episode"] = "EP52"
    m53 = pd.read_csv(EP53 / "execution_r1/results/account_metrics.csv")
    m53 = m53[m53["arm"].isin(EP53_NEW)].copy()
    m53["episode"] = "EP53"
    m54 = pd.read_csv(EP54 / "execution_r1/results/account_metrics.csv")
    existing = set(m52["arm"]) | set(m53["arm"])
    m54 = m54[~m54["arm"].isin(existing)].copy()
    m54["episode"] = "EP54"

    cols = [
        "episode", "phase", "arm", "net", "cagr", "full_mdd", "seg1_mdd", "seg2_mdd",
        "calmar", "full_mean_stock", "fees", "fill", "minimum_commission_count",
        "peak", "trough", "recovery",
    ]
    all_df = pd.concat([m52[cols], m53[cols], m54[cols]], ignore_index=True)
    assert len(m52) == 232 and len(m53) == 18 and len(m54) == 34
    assert len(all_df) == 284, f"Expected 284 unique historical books, got {len(all_df)}"
    print(f"[PASS] Unified {len(all_df)} unique historical books (EP52=232, EP53=18, EP54=34).")
    return all_df


def load_daily_paths(arms: list[str]) -> tuple[dict[tuple[str, int], pd.Series], pd.Series]:
    """Load exact 1,392-point NAV paths (inception + 1,390 closes + terminal open) and CSI300 TR."""
    d52 = pd.read_parquet(EP52 / "execution_r1/results/daily_accounts.parquet", columns=["date", "phase", "arm", "nav"])
    d54 = pd.read_parquet(EP54 / "execution_r1/results/daily_accounts.parquet", columns=["date", "phase", "arm", "nav"])
    arms52 = set(d52["arm"].unique())
    arms54 = set(d54["arm"].unique())

    ref_dates = pd.read_parquet(
        PENDING / "50_two_step_execution_and_shadow_book/followup_r1/results/F0/M2_liq_5000000_drift_daily.parquet",
        columns=["i", "date"],
    )
    i_to_date = dict(zip(ref_dates["i"], pd.to_datetime(ref_dates["date"])))

    paths: dict[tuple[str, int], pd.Series] = {}
    inception_ts = pd.Timestamp("2021-01-08")
    for arm in arms:
        for phase in (0, 1):
            if arm in EP53_NEW:
                b = pd.read_parquet(EP53 / f"execution_r1/results/books/p{phase}/{arm}/daily.parquet")
                idx = pd.to_datetime(b["date"]) if "date" in b.columns else pd.Index([i_to_date[int(x)] for x in b["i"]])
                s = pd.Series(b["nav"].to_numpy(), index=idx).sort_index()
            elif arm in arms52:
                sub = d52[(d52["arm"] == arm) & (d52["phase"] == phase)]
                s = pd.Series(sub["nav"].to_numpy(), index=pd.to_datetime(sub["date"])).sort_index()
            elif arm in arms54:
                sub = d54[(d54["arm"] == arm) & (d54["phase"] == phase)]
                s = pd.Series(sub["nav"].to_numpy(), index=pd.to_datetime(sub["date"])).sort_index()
            else:
                raise KeyError(f"Missing daily path for {arm} p{phase}")
            assert len(s) == 1391
            full = pd.concat([pd.Series([CAPITAL], index=[inception_ts]), s])
            paths[arm, phase] = full

    # Load CSI 300 Total Return on ordinary closes (2021-01-08 base through 2026-10-09)
    raw_idx = json.loads((PENDING / "36_csi300_alpha_discovery_and_index_enhancement/private/net_excess_20261116/H00300.CSI.json").read_text())
    rows = raw_idx["data"]["items"] if "data" in raw_idx and "items" in raw_idx["data"] else raw_idx
    if isinstance(rows, dict):
        bench = pd.Series({pd.Timestamp(k): float(v) for k, v in rows.items()}).sort_index()
    else:
        fields = raw_idx["data"]["fields"]
        df_b = pd.DataFrame(rows, columns=fields)
        bench = pd.Series(df_b["close"].astype(float).to_numpy(), index=pd.to_datetime(df_b["trade_date"])).sort_index()
    valid_dates = [d for d in paths["C00", 0].index[:-1] if d in bench.index]
    bench = bench.loc[valid_dates]
    bench = bench / bench.iloc[0] * CAPITAL
    return paths, bench


def summarize_business_table(all_df: pd.DataFrame, paths: dict[tuple[str, int], pd.Series]) -> pd.DataFrame:
    piv = all_df.pivot(index=["episode", "arm"], columns="phase")
    rows = []
    for (ep, arm), r in piv.iterrows():
        net0, net1 = float(r["net", 0]), float(r["net", 1])
        cagr0, cagr1 = float(r["cagr", 0]), float(r["cagr", 1])
        mdd0, mdd1 = float(r["full_mdd", 0]), float(r["full_mdd", 1])
        s2_0, s2_1 = float(r["seg2_mdd", 0]), float(r["seg2_mdd", 1])
        cal0, cal1 = float(r["calmar", 0]), float(r["calmar", 1])
        eq0, eq1 = float(r["full_mean_stock", 0]), float(r["full_mean_stock", 1])

        # Verify path reconstruction & compute Segment 2 Calmar for focus arms
        seg2_cal = [np.nan, np.nan]
        if (arm, 0) in paths:
            for p_idx, (n_ref, c_ref, m_ref, cal_ref, s2_ref) in enumerate([
                (net0, cagr0, mdd0, cal0, s2_0),
                (net1, cagr1, mdd1, cal1, s2_1),
            ]):
                nav = paths[arm, p_idx]
                dd = 1.0 - nav / nav.cummax()
                years = (nav.index[-1] - nav.index[1]).days / 365.25
                rec_net = nav.iloc[-1] / CAPITAL - 1.0
                rec_cagr = (nav.iloc[-1] / CAPITAL) ** (1.0 / years) - 1.0
                rec_mdd = float(dd.max())
                np.testing.assert_allclose([rec_net, rec_cagr, rec_mdd, rec_cagr / rec_mdd],
                                           [n_ref, c_ref, m_ref, cal_ref], rtol=1e-10, atol=1e-10)
                closes = nav.iloc[1:-1]
                s2 = closes.loc["2025-03-03":"2026-10-09"]
                s2_base = closes.at[pd.Timestamp("2025-02-28")]
                s2_years = (pd.Timestamp("2026-10-09") - pd.Timestamp("2025-02-28")).days / 365.25
                s2_cagr = (s2.iloc[-1] / s2_base) ** (1.0 / s2_years) - 1.0
                seg2_cal[p_idx] = float(s2_cagr / s2_ref)

        rows.append({
            "episode": ep,
            "arm": arm,
            "net_p0_pct": net0 * 100.0,
            "net_p1_pct": net1 * 100.0,
            "abs_net_spread_pp": abs(net0 - net1) * 100.0,
            "cagr_p0_pct": cagr0 * 100.0,
            "cagr_p1_pct": cagr1 * 100.0,
            "worse_cagr_pct": min(cagr0, cagr1) * 100.0,
            "mdd_p0_pct": mdd0 * 100.0,
            "mdd_p1_pct": mdd1 * 100.0,
            "worse_mdd_pct": max(mdd0, mdd1) * 100.0,
            "seg2_mdd_p0_pct": s2_0 * 100.0,
            "seg2_mdd_p1_pct": s2_1 * 100.0,
            "worse_seg2_mdd_pct": max(s2_0, s2_1) * 100.0,
            "calmar_p0": cal0,
            "calmar_p1": cal1,
            "worse_calmar": min(cal0, cal1),
            "seg2_calmar_p0": seg2_cal[0],
            "seg2_calmar_p1": seg2_cal[1],
            "worse_seg2_calmar": min(seg2_cal),
            "mean_stock_pct": 0.5 * (eq0 + eq1) * 100.0,
            "mean_fees_wan": 0.5 * (float(r["fees", 0]) + float(r["fees", 1])) / 1e4,
        })
    summary = pd.DataFrame(rows).set_index("arm")

    focus_ids = [m[1] for m in FOCUS_METHODS]
    print("\n=== FULL CALMAR, RETURN & MDD BENCHMARK FOR ALL SELECTED METHODS ===")
    cols_show = [
        "episode", "net_p0_pct", "net_p1_pct", "cagr_p0_pct", "cagr_p1_pct",
        "mdd_p0_pct", "mdd_p1_pct", "calmar_p0", "calmar_p1", "worse_calmar",
        "seg2_mdd_p0_pct", "seg2_mdd_p1_pct", "worse_seg2_calmar",
    ]
    print(summary.loc[focus_ids, cols_show].round(3).to_string())
    return summary


def summarize_extension_and_friction() -> pd.DataFrame:
    ext = pd.read_csv(EP54 / "execution_r1/extension/account_metrics.csv")
    assert len(ext) == 40
    static = pd.read_csv(PENDING / "55_static_extension/execution_r1/results/account_metrics.csv")
    assert len(static) == 14
    ext = pd.concat([ext, static], ignore_index=True)
    piv = ext.pivot(index="arm", columns="phase")
    out = pd.DataFrame({
        "ext_net_p0_pct": piv["extension_net", 0] * 100.0,
        "ext_net_p1_pct": piv["extension_net", 1] * 100.0,
        "ext_worse_net_pct": np.minimum(piv["extension_net", 0], piv["extension_net", 1]) * 100.0,
        "ext_worse_mdd_pct": np.maximum(piv["mdd", 0], piv["mdd", 1]) * 100.0,
        "ext_min_fill_pct": np.minimum(piv["fill", 0], piv["fill", 1]) * 100.0,
    })
    return out


def draw_pareto_and_extension(summary: pd.DataFrame, ext: pd.DataFrame, out_path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["axes.unicode_minus"] = False
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.0, 5.6), dpi=160)

    ep52_dyn = ["V12", "V13", "V14", "VD", "VS", "VT", "VE", "AH", "AR", "AI", "AT", "AM", "W12", "W18", "WP", "WC", "WR", "WH", "B01", "B02", "B03", "B04", "S06", "G01", "G02"]
    r5_parking = ["P00", "P_LEG", "P_SLEEVE", "H5_SPLIT", "RIDGE_SPLIT", "DELAY3", "CAP125", "SEMI20", "POSTSALE", "DONOR_MEAN", "INTRA_BAND"]
    r10_parking = ["TEN_DRIFT", "TEN_CORRIDOR", "TEN_CAP", "TEN_DONOR", "TEN_INTRA", "TEN_SEMI", "TEN_BOND", "TEN_CREDIT", "TEN_CAP_BOND"]
    static_ladder = ["F02", "C05", "R5_BOND", "R5_MIX", "R10_CASH", "R10_BOND", "R10_MIX", "C01", "R10_FULL"]

    k_caps = [idx for idx in summary.index if idx.startswith("K")]
    groups = [k_caps, ep52_dyn, r5_parking, r10_parking, static_ladder]
    covered = [name for group in groups for name in group]
    assert len(covered) == len(set(covered))
    other = summary.index.difference(covered)
    assert len(covered) + len(other) == len(summary) == 142
    ax1.scatter(summary.loc[other, "worse_mdd_pct"], summary.loc[other, "worse_cagr_pct"],
                marker="x", color="#67617c", s=24, label=f"Other registered arms ({len(other)})")
    ax1.plot(summary.loc[k_caps, "worse_mdd_pct"], summary.loc[k_caps, "worse_cagr_pct"],
             color="#aaaaaa", marker=".", markersize=3, linewidth=0.8, linestyle="--", label="EP52 Fixed Stock Caps (K040-K100)", zorder=1)
    ax1.scatter(summary.loc[ep52_dyn, "worse_mdd_pct"], summary.loc[ep52_dyn, "worse_cagr_pct"],
                c="#999999", s=26, alpha=0.65, label="EP52 Dynamic Cut / Veto (25 arms)", zorder=2)
    ax1.scatter(summary.loc[r5_parking, "worse_mdd_pct"], summary.loc[r5_parking, "worse_cagr_pct"],
                c="#dd8452", marker="^", s=44, alpha=0.88, label="EP52-54 R5 Dynamic Reserve (11 arms)", zorder=3)
    ax1.scatter(summary.loc[r10_parking, "worse_mdd_pct"], summary.loc[r10_parking, "worse_cagr_pct"],
                c="#c44e52", marker="s", s=44, alpha=0.88, label="EP54 R10 Dynamic Reserve (9 arms)", zorder=4)
    ax1.scatter(summary.loc[static_ladder, "worse_mdd_pct"], summary.loc[static_ladder, "worse_cagr_pct"],
                c="#2b7bba", marker="o", s=64, edgecolor="black", linewidth=0.6, label="Static Defense + Corridor Ladder", zorder=5)

    annotations = {
        "F02": (-3.0, 0.55),
        "R10_FULL": (0.4, 0.25),
        "R10_MIX": (-2.8, 0.45),
        "R10_BOND": (1.3, 0.50),
        "R5_MIX": (-3.8, -0.05),
        "C05": (-2.0, 0.40),
        "P_LEG": (-3.8, -0.65),
        "TEN_INTRA": (-4.2, 0.75),
        "TEN_DONOR": (0.5, -0.15),
        "TEN_CORRIDOR": (1.2, -0.35),
        "V13": (0.5, -0.25),
    }
    for name, (dx, dy) in annotations.items():
        r = summary.loc[name]
        ax1.annotate(
            name,
            (r["worse_mdd_pct"], r["worse_cagr_pct"]),
            xytext=(r["worse_mdd_pct"] + dx, r["worse_cagr_pct"] + dy),
            fontsize=8.0,
            fontweight="bold" if name in ("R10_MIX", "R10_FULL", "R10_BOND") else "normal",
            arrowprops=dict(arrowstyle="-", color="#888888", lw=0.6, shrinkA=0, shrinkB=3),
        )

    ax1.set_title("A. Worst-Phase CAGR vs Worst-Phase MDD (2021.01 - 2026.10)", fontsize=10.5, fontweight="bold")
    ax1.set_xlabel("Worst-Phase Full-Period Maximum Drawdown (%)")
    ax1.set_ylabel("Worst-Phase Net CAGR (%)")
    ax1.margins(x=0.08, y=0.12)
    ax1.grid(True, alpha=0.25)
    ax1.legend(loc="lower right", fontsize=7.8, frameon=True)

    order = ["R10_FULL", "R10_MIX", "R10_BOND", "R10_CASH", "SEMI20", "TEN_DRIFT", "P_LEG", "P_SLEEVE", "H5_SPLIT", "CAP125", "TEN_CORRIDOR", "TEN_CAP", "TEN_BOND", "TEN_INTRA", "TEN_DONOR", "DELAY3"]
    y = np.arange(len(order))
    h = 0.35
    ax2.barh(y - h / 2, ext.loc[order, "ext_net_p0_pct"], height=h, color="#4c72b0", label="Phase 0 (39d Extension)")
    ax2.barh(y + h / 2, ext.loc[order, "ext_net_p1_pct"], height=h, color="#64b5cd", label="Phase 1 (39d Extension)")
    ax2.axvline(-6.34, color="#c44e52", linestyle="--", linewidth=1.3, label="CSI 300 Total Return (-6.34%)")
    ax2.axvline(0.0, color="#555555", linewidth=0.8)
    ax2.set_yticks(y)
    ax2.set_yticklabels(order, fontsize=8.5)
    ax2.invert_yaxis()
    ax2.set_title("B. EP54 / EP55 39-Session Extension Net Return (2026.10.13 - 12.04)", fontsize=10.5, fontweight="bold")
    ax2.set_xlabel("Net Return over 39 Complete Sessions (%)")
    ax2.grid(True, axis="x", alpha=0.25)
    ax2.legend(loc="lower left", fontsize=8.0, frameon=True)

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    print(f"[PASS] Saved figure -> {out_path}")


def _plot_curve_grid(
    panels: list[tuple[str, list[tuple[str, str]]]],
    paths: dict[tuple[str, int], pd.Series],
    bench: pd.Series,
    summary: pd.DataFrame,
    out_path: Path,
    figsize: tuple[float, float],
    include_benchmark_on_first: bool = False,
) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["axes.unicode_minus"] = False
    nrows = len(panels)
    fig, axes = plt.subplots(nrows, 2, figsize=figsize, dpi=160, sharex=True)
    if nrows == 1:
        axes = np.array([axes])

    for row_idx, (title_prefix, items) in enumerate(panels):
        ax_ret, ax_dd = axes[row_idx, 0], axes[row_idx, 1]
        if include_benchmark_on_first and row_idx == 0:
            b_ret = (bench / CAPITAL - 1.0) * 100.0
            b_dd = -(1.0 - bench / bench.cummax()) * 100.0
            ax_ret.plot(b_ret.index, b_ret.values, color="#888888", lw=1.1, ls=":", label="CSI300 TR (-9.4%)")
            ax_dd.plot(b_dd.index, b_dd.values, color="#888888", lw=1.1, ls=":", label="CSI300 TR (MDD 41.6%)")

        for arm, color in items:
            s = summary.loc[arm]
            nav0, nav1 = paths[arm, 0], paths[arm, 1]
            ret0 = (nav0 / CAPITAL - 1.0) * 100.0
            ret1 = (nav1 / CAPITAL - 1.0) * 100.0
            dd0 = -(1.0 - nav0 / nav0.cummax()) * 100.0
            dd1 = -(1.0 - nav1 / nav1.cummax()) * 100.0
            is_ref = arm == "R10_MIX" and "Static" not in title_prefix
            lw = 1.8 if arm in ("R10_MIX", "R10_FULL", "R10_BOND", "P_LEG", "TEN_INTRA") else 1.35
            lbl_ret = f"{arm} ({s['net_p0_pct']:.0f}/{s['net_p1_pct']:.0f}% | Cal {s['calmar_p0']:.2f}/{s['calmar_p1']:.2f})"
            lbl_dd = f"{arm} (MDD {s['mdd_p0_pct']:.1f}/{s['mdd_p1_pct']:.1f}%)"
            ax_ret.plot(ret0.index, ret0.values, color=color, lw=lw, ls="-", alpha=0.92, label=lbl_ret)
            ax_ret.plot(ret1.index, ret1.values, color=color, lw=max(0.9, lw - 0.35), ls="--", alpha=0.65)
            ax_dd.plot(dd0.index, dd0.values, color=color, lw=lw, ls="-", alpha=0.92, label=lbl_dd)
            ax_dd.plot(dd1.index, dd1.values, color=color, lw=max(0.9, lw - 0.35), ls="--", alpha=0.65)

        ax_ret.axhline(0.0, color="#666666", lw=0.7)
        ax_dd.axhline(0.0, color="#666666", lw=0.7)
        ax_ret.set_title(f"{title_prefix} — Cumulative Net Return (Solid=p0, Dashed=p1)", fontsize=9.8, fontweight="bold")
        ax_dd.set_title(f"{title_prefix} — Underwater Drawdown / MDD Path", fontsize=9.8, fontweight="bold")
        ax_ret.set_ylabel("Cumulative Return (%)")
        ax_dd.set_ylabel("Drawdown (%)")
        ax_dd.set_ylim(-36 if row_idx == 0 and include_benchmark_on_first else -30, 1.5)
        ax_ret.grid(True, alpha=0.25)
        ax_dd.grid(True, alpha=0.25)
        ax_ret.legend(loc="upper left", fontsize=7.3, frameon=True, ncol=1)
        ax_dd.legend(loc="lower right", fontsize=7.3, frameon=True, ncol=1)

    axes[-1, 0].set_xlabel("Date (2021-01 to 2026-10)")
    axes[-1, 1].set_xlabel("Date (2021-01 to 2026-10)")
    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    print(f"[PASS] Saved figure -> {out_path}")


def draw_calmar_ranking(summary: pd.DataFrame, out_path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    plt.rcParams["axes.unicode_minus"] = False
    group_colors = {
        "Full-Equity Base": ("#3b5b92", "#7b96c4"),
        "Static Defense": ("#1b7837", "#5aae61"),
        "Exposure Cut & Veto": ("#737373", "#bdbdbd"),
        "R5 Dynamic Reserve": ("#d95f02", "#fdae6b"),
        "R10 Dynamic Reserve": ("#cb181d", "#fb6a4a"),
    }
    records = []
    for fam, arm, _ in FOCUS_METHODS:
        r = summary.loc[arm]
        records.append((fam, arm, r["calmar_p0"], r["calmar_p1"], r["worse_calmar"], r["worse_cagr_pct"], r["worse_mdd_pct"]))
    records.sort(key=lambda x: x[4], reverse=True)

    fig, ax = plt.subplots(figsize=(13.8, 10.2), dpi=160)
    y = np.arange(len(records))
    h = 0.38
    for idx, (fam, arm, c0, c1, cw, cagr_w, mdd_w) in enumerate(records):
        col0, col1 = group_colors[fam]
        ax.barh(idx - h / 2, c0, height=h, color=col0, alpha=0.92)
        ax.barh(idx + h / 2, c1, height=h, color=col1, alpha=0.88)
        x_max = max(c0, c1)
        ax.text(
            x_max + 0.008,
            idx,
            f"Calmar {c0:.3f} / {c1:.3f} (worse={cw:.3f} | CAGR {cagr_w:.1f}%, MDD {mdd_w:.1f}%)",
            va="center",
            fontsize=7.4,
            fontweight="bold" if arm in ("R10_MIX", "R10_BOND", "R10_FULL", "P_LEG", "TEN_INTRA") else "normal",
        )

    ax.axvline(summary.loc["R10_MIX", "worse_calmar"], color="#1b7837", ls="--", lw=1.1, alpha=0.7)
    ax.set_yticks(y)
    ax.set_yticklabels([r[1] for r in records], fontsize=8.2)
    ax.invert_yaxis()
    ax.set_xlim(0, 1.18)
    ax.set_xlabel("Full-Period Net Calmar Ratio = CAGR / Max Drawdown (Top bar = Phase 0, Bottom bar = Phase 1)")
    ax.set_title(f"Calmar Ratio Ranking Across All {len(records)} Representative Methods (Sorted by Worst-Phase Calmar)", fontsize=11.0, fontweight="bold")
    ax.grid(True, axis="x", alpha=0.25)

    legend_handles = [
        Patch(facecolor=c[0], label=f"{fam} (Dark=p0, Light=p1)")
        for fam, c in group_colors.items()
    ]
    ax.legend(handles=legend_handles, loc="lower right", fontsize=8.2, frameon=True)
    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    print(f"[PASS] Saved figure -> {out_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--figure", action="store_true", help="generate all four cross-episode figures")
    args = parser.parse_args()
    verify_all_deliveries()
    subprocess.run(["sha256sum", "--quiet", "--check", "delivery.sha256"],
                   cwd=PENDING / "55_static_extension/execution_r1", check=True)
    all_df = load_unified_historical()
    focus_arms = [m[1] for m in FOCUS_METHODS]
    paths, bench = load_daily_paths(focus_arms)
    summary = summarize_business_table(all_df, paths)
    ext = summarize_extension_and_friction()

    if args.figure:
        draw_pareto_and_extension(summary, ext, HERE / "ep52_ep54_pareto_and_extension.png")
        _plot_curve_grid(
            panels=[
                ("1. Full-Equity Base Evolution", [("C00", "#8c96c6"), ("C01", "#4eb3d3"), ("S01", "#fd8d3c"), ("R10_FULL", "#08519c")]),
                ("2. Static Ring-Fenced Defense + Corridor", [("C05", "#999999"), ("F01", "#a1d99b"), ("R5_MIX", "#fc9272"), ("R10_CASH", "#6baed6"), ("R10_BOND", "#2171b5"), ("R10_MIX", "#006d2c")]),
                ("3. Exposure Caps, Vol Cut, Watermark & Veto", [("R10_MIX", "#006d2c"), ("C02", "#2b8cbe"), ("K088", "#7bccc4"), ("W12", "#fd8d3c"), ("VD", "#8856a7"), ("V13", "#e34a33"), ("G01", "#525252")]),
            ],
            paths=paths,
            bench=bench,
            summary=summary,
            out_path=HERE / "static_and_cut_equity_mdd.png",
            figsize=(14.5, 11.8),
            include_benchmark_on_first=True,
        )
        _plot_curve_grid(
            panels=[
                ("4. Five-Sleeve (R5) Dynamic Cash Reserve", [("R10_MIX", "#006d2c"), ("P00", "#984ea3"), ("P_LEG", "#e41a1c"), ("RIDGE_SPLIT", "#ff7f00"), ("CAP125", "#377eb8"), ("P_SLEEVE", "#a65628"), ("POSTSALE", "#f781bf"), ("DELAY3", "#666666")]),
                ("5. Ten-Sleeve (R10) Dynamic Reserve & ETF", [("R10_MIX", "#006d2c"), ("TEN_DONOR", "#984ea3"), ("TEN_INTRA", "#e41a1c"), ("TEN_CORRIDOR", "#377eb8"), ("TEN_CAP", "#ff7f00"), ("TEN_DRIFT", "#a65628"), ("TEN_BOND", "#4daf4a"), ("TEN_CAP_BOND", "#666666")]),
            ],
            paths=paths,
            bench=bench,
            summary=summary,
            out_path=HERE / "dynamic_parking_equity_mdd.png",
            figsize=(14.5, 8.2),
            include_benchmark_on_first=False,
        )
        draw_calmar_ranking(summary, HERE / "calmar_comparison_all_methods.png")


if __name__ == "__main__":
    main()

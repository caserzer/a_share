"""Reconstruct the EP52 cash review from the sealed accounts. Use --figure to redraw the plot."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
RESULTS = HERE.parents[1] / "pending/52_spot_drawdown_controls/execution_r1/results"
CAPITAL = 5_000_000
STATIC = ["C04", "C05"]
DYNAMIC = (
    "V12 V13 V14 VD VS VT VE AH AR AI AT AM W12 W18 WP WC WR WH B01 B04 G01 S06"
).split()


def reconstruct(daily, metrics):
    """Check the two endpoints, all ordinary closes, execution totals and monthly net returns."""
    months = {}
    for key, book in daily.groupby(["phase", "arm"]):
        book = book.set_index("date").sort_index()
        assert len(book) == 1391 and book.index.is_unique
        assert book.index[0] == pd.Timestamp("2021-01-11")
        assert book.index[-1] == pd.Timestamp("2026-10-12")
        path = np.r_[CAPITAL, book.nav.to_numpy()]
        depths = 1 - book.nav / book.nav.cummax().clip(lower=CAPITAL)
        assert depths.idxmax() == pd.Timestamp(metrics.at[key, "trough"]).normalize()
        drawdown = depths.max()
        years = (book.index[-1] - book.index[0]).days / 365.25
        cagr = (path[-1] / CAPITAL) ** (1 / years) - 1
        closes = book.iloc[:-1]
        checked = pd.Series({
            "net": path[-1] / CAPITAL - 1, "cagr": cagr, "full_mdd": drawdown,
            "calmar": cagr / drawdown, "full_mean_stock": (closes.stock_value / closes.nav).mean(),
            "mean_cash": (closes.cash / closes.nav).mean(), "fill": book.matched.sum() / book.plan.sum(),
            "minimum_commission_count": book.min_triggers.sum(), "fees": book.fee.sum(),
        })
        np.testing.assert_allclose(checked, metrics.loc[key, checked.index].astype(float),
                                   rtol=1e-11, atol=1e-10)
        month_ends = closes.nav.groupby(closes.index.to_period("M")).last()
        months[key] = month_ends.pct_change().loc["2021-02":"2026-09"]
    assert len(months) == len(metrics) == 232
    monthly = pd.DataFrame(months)
    assert len(monthly) == 68 and monthly.notna().all().all()
    return monthly


def dominators(books, candidate):
    eligible = (books.cagr >= candidate.cagr) & (books.full_mdd <= candidate.full_mdd)
    strict = (books.cagr > candidate.cagr) | (books.full_mdd < candidate.full_mdd)
    return books.index[eligible & strict].tolist()


def compare_arms(books):
    baseline = books.loc["C00"]
    dynamic = books.loc[DYNAMIC]
    exceptions = [n for n, arm in dynamic.iterrows() if not dominators(books.loc[STATIC], arm)]
    print(f"Static dominance: {len(dynamic) - len(exceptions)}/{len(dynamic)}; exceptions: {exceptions}")
    for n in ["C04", "C05", "P00"]:
        arm = books.loc[n]
        rank = [int(books[c].rank(ascending=asc, method="min").loc[n])
                for c, asc in [("cagr", False), ("full_mdd", True), ("calmar", False)]]
        print(n, "CAGR/MDD/Calmar ranks", rank, "dominators", dominators(books, arm))
    ratio = (baseline.cagr - books.cagr) / (baseline.full_mdd - books.full_mdd).where(
        books.full_mdd < baseline.full_mdd)
    for names in [STATIC, [n for n in DYNAMIC if n.startswith(("V", "A", "W"))]]:
        losses = 100 * (baseline.net - books.loc[names, "net"])
        print("CAGR cost per MDD point:", ratio[names].round(3).to_dict())
        print("Range of cumulative return forgone (pp):", round(losses.min(), 2), round(losses.max(), 2))


def paired_returns(monthly, registered):
    # Replay the registered three-month moving-block calculation on reconstructed monthly returns.
    count = len(monthly)
    starts = np.random.default_rng(4601).integers(0, count - 2, size=(10_000, (count + 2) // 3))
    sample = (starts[:, :, None] + np.arange(3)).reshape(len(starts), -1)[:, :count]
    for arm, control in [("VT", "V13"), ("VE", "VT"), ("VD", "V13"), ("C02", "C00"),
                         ("B02", "V13"), ("WC", "VT"), ("G03", "G01"), ("G02", "C00"),
                         ("S06", "C00"), ("S01", "C00"), ("F01", "C04"), ("F03", "C04"),
                         ("F02", "C04"), ("F04", "C04"), ("F05", "F01"), ("F06", "F04"),
                         ("F07", "C04"), ("P00", "C00"), ("P00", "C04"),
                         ("P00", "C05"), ("P01", "P00"), ("P02", "P00")]:
        gap = 10000 * (monthly[arm] - monthly[control]).to_numpy()
        values = np.r_[gap.mean(), np.quantile(gap[sample].mean(axis=1), [.025, .975])]
        if (arm, control) in registered.index:
            cols = ["monthly_net_gap_bp", "ci_low_bp", "ci_high_bp"]
            np.testing.assert_allclose(values, registered.loc[(arm, control), cols], atol=1e-9)
            source = "registered"
        else:
            source = "review"
        print(f"{arm} - {control} ({source}), monthly bp and 95% interval:", values.round(2))


def reserve_flows(phase, metrics):
    folder = RESULTS / f"books/p{phase}/P00"
    day = pd.read_parquet(folder / "daily.parquet").set_index("i").sort_index()
    reserve = pd.read_parquet(folder / "treasury.parquet").set_index("i").sort_index()
    flows = pd.read_parquet(folder / "treasury_transfers.parquet")
    flows["leg"] = np.where(flows.p < 5, "Ridge", "H5")
    to_reserve = flows.pivot_table(index="i", columns="leg", values="to_fund_cents",
                                   aggfunc="sum", fill_value=0).reindex(day.index, fill_value=0)
    np.testing.assert_array_equal(to_reserve.sum(axis=1), reserve.to_fund_cents)
    np.testing.assert_allclose(to_reserve.sum(axis=1).cumsum() / 100, reserve.reserve_cash, atol=1e-7)
    assert reserve.reserve_cash.iloc[-1] == 0
    trough = (1 - day.nav / day.nav.cummax().clip(lower=CAPITAL)).idxmax()
    at_trough = -to_reserve.loc[:trough].sum() / 100
    print("At the MDD trough:", day.at[trough, "date"], "reserve cash (CNY):",
          reserve.at[trough, "reserve_cash"], "net transfers to legs (CNY):", at_trough.to_dict())
    returned = -to_reserve.loc[reserve.to_fund_cents < 0] / 100
    to_h5_only = returned.loc[returned.Ridge == 0, "H5"]
    largest = returned.sum(axis=1).idxmax()
    print("CNY returned, maximum day:", day.at[largest, "date"], returned.loc[largest].to_dict())
    print("H5-only / all return days:", len(to_h5_only), "/", len(returned),
          "largest H5-only (CNY):", to_h5_only.max())
    sleeves = pd.read_parquet(folder / "sleeves.parquet")
    terminal = sleeves.loc[sleeves.i == day.index[-1]].copy()
    terminal["leg"] = np.where(terminal.p < 5, "Ridge", "H5")
    assets = ["cash", "earmark", "receivable", "stock_value"]
    ending = terminal.groupby("leg")[assets].sum().sum(axis=1)
    incoming = -to_reserve.sum() / 100
    initial = pd.Series({"Ridge": 3_500_000, "H5": 1_500_000})
    pnl = ending - initial - incoming
    np.testing.assert_allclose(pnl.sum(), day.nav.iloc[-1] - CAPITAL, rtol=0, atol=1e-6)
    print("Net transfer to leg (CNY):", incoming.round(2).to_dict())
    print("Trading P&L net of transfers (CNY):", pnl.round(2).to_dict())
    for name in ("P00", "P01", "P02"):
        arm_folder = RESULTS / f"books/p{phase}/{name}"
        arm_days = pd.read_parquet(arm_folder / "daily.parquet").set_index("i").sort_index()
        arm_sleeves = pd.read_parquet(arm_folder / "sleeves.parquet")
        legs = arm_sleeves.groupby(["i", arm_sleeves.p.ge(5)]).stock_value.sum().unstack()
        np.testing.assert_allclose(legs.sum(axis=1), arm_days.stock_value, atol=1e-6, rtol=0)
        closes = arm_days.iloc[:-1]
        exposure = legs.loc[closes.index].div(closes.nav, axis=0).mean().reindex([False, True])
        reported = metrics.loc[name, ["mean_ridge_stock", "mean_h5_stock"]].to_numpy(dtype=float)
        np.testing.assert_allclose(exposure, reported, atol=1e-12, rtol=0)
        print(f"{name} mean closing exposure (Ridge, H5): {exposure.iloc[0]:.2%}, {exposure.iloc[1]:.2%}")
        treasury = pd.read_parquet(arm_folder / "treasury.parquet").set_index("i")
        ordinary = treasury.loc[closes.index]  # The terminal opening only carries the prior balance.
        for direction, rows in (("withhold", ordinary[ordinary.requested_cents > 0]),
                                ("release", ordinary[ordinary.requested_cents < 0])):
            requested = rows.requested_cents.abs()
            paid = rows.to_fund_cents.abs()
            print(f"{name} {direction}: {len(rows)} request days, {paid.gt(0).sum()} paid days, "
                  f"amount-weighted fill {paid.sum() / requested.sum():.2%}, "
                  f"equal-day fill {(paid / requested).mean():.2%}, "
                  f"daily request / paid (CNY) {requested.mean()/100:,.2f} / {paid.mean()/100:,.2f}")


def event_diagnostics(phase, daily, rebounds):
    nav = daily.pivot(index="date", columns="arm", values="nav").sort_index()
    events = rebounds[rebounds.arm == "C00"].set_index("date").sort_index()
    assert events.index.is_unique and events.top_ten.sum() == 10 and events.ep45.sum() == 3
    overlap = (events.top_ten & events.ep45).sum()
    print(f"Rebound dates: {len(events)} unique, {overlap} in both lists, "
          f"mean benchmark return {events.benchmark.mean():.2%}")
    ratio = nav.V13 / nav.C04
    log_gap = np.log(ratio).diff()
    log_gap.iloc[0] = np.log(ratio.iloc[0])  # Both accounts start at the same capital.
    np.testing.assert_allclose(log_gap.sum(), np.log(ratio.iloc[-1]))
    w12_gap = nav.W12.pct_change() - nav.C04.pct_change()
    print(f"V13 share of full log gap vs C04 on rebound dates: "
          f"{log_gap.loc[events.index].sum() / log_gap.sum():.1%}; "
          f"W12 mean daily gap vs C04: {10000 * w12_gap.loc[events.index].mean():.1f} bp")

    for name in ("F05", "F06", "F07"):
        ledger = pd.read_parquet(RESULTS / f"books/p{phase}/{name}/treasury.parquet")
        ordinary = ledger.sort_values("i").iloc[:-1]
        carried = ordinary.remaining_cents.shift(1, fill_value=0)
        # funds52.py carries an outstanding order until it clears or the desired direction changes.
        issued = ordinary.requested_cents.ne(0) & ordinary.requested_cents.ne(carried)
        print(f"{name}: {issued.sum()} new band instructions, "
              f"{ordinary.to_fund_cents.ne(0).sum()} transfer days")
    np.testing.assert_array_equal(nav.F06, nav.F04)


def seat_tails():
    """Compare gross fixed-horizon returns for removed and retained H5 seats in G01 phase 0."""
    private = RESULTS.parents[2] / "36_csi300_alpha_discovery_and_index_enhancement/private"
    days = pd.read_parquet(private / "market.parquet", columns=[]).index
    symbols = pd.read_parquet(private / "close.parquet").columns
    prices = pd.read_parquet(private / "qfq_close.parquet").reindex(index=days, columns=symbols)
    folder = RESULTS / "books/p0/G01"
    book = pd.read_parquet(folder / "daily.parquet").set_index("i").sort_index()
    np.testing.assert_array_equal(days[book.index].to_numpy(), pd.to_datetime(book.date).to_numpy())
    removed = pd.read_parquet(folder / "decisions.parquet").query("p >= 5 and change == 'removed'")
    retained = pd.read_parquet(folder / "selections.parquet").query("h == 5")
    matrix = prices.to_numpy()
    for label, seats in (("removed", removed), ("retained", retained)):
        mature = seats[seats.i + 5 < book.index[-1]]
        start, symbol = mature.i.to_numpy(), mature.j.to_numpy()
        entry, end = matrix[start, symbol], matrix[start + 5, symbol]
        priced = np.isfinite(entry) & np.isfinite(end) & (entry > 0) & (end > 0)
        returns = end[priced] / entry[priced] - 1
        low, high = np.quantile(returns, [.05, .95])
        print(f"G01 p0 H5 {label}: {len(returns)}/{len(seats)} priced and mature, "
              f"P5 {low:.2%}, P95 {high:.2%}")


def business_diagnostics(metrics, daily):
    em = pd.read_csv(RESULTS / "exposure_matched.csv")
    em_full = em[em.window == "full"].set_index(["phase", "arm"])
    resp = pd.read_csv(RESULTS / "exposure_response_summary.csv").set_index(["phase", "arm", "sessions"])
    reb = pd.read_csv(RESULTS / "rebounds.csv", parse_dates=["date"])
    print("\n--- Business Diagnostics ---")
    troughs = pd.to_datetime(metrics.trough).dt.normalize()
    print("Accounts with MDD trough on 2022-04-26:", troughs.eq("2022-04-26").sum(), "/", len(metrics))
    for arm in ("C00", "C01", "S01", "P00", "P01", "P02", "P03"):
        gap = 100 * (metrics.loc[(0, arm), "net"] - metrics.loc[(1, arm), "net"])
        print(f"Phase net return gap (p0 - p1, pp) for {arm}: {gap:+.2f}")
    for phase in (0, 1):
        events = reb[reb.phase == phase]
        event_diagnostics(phase, daily[daily.phase == phase], events)
        sub_reb = events.groupby("arm")[["previous_stock", "net"]].mean() * 100
        print(f"Phase {phase} rebound prev_stock (%):",
              sub_reb.loc[["C00", "C04", "V13", "VD", "VT", "P00"], "previous_stock"].round(2).to_dict())
        d1 = {a: round(100 * resp.loc[(phase, a, 1), "average_stock_change"], 2)
              for a in ("V13", "VD", "VT", "W12", "B02", "P00")}
        d5 = {a: round(100 * resp.loc[(phase, a, 5), "average_stock_change"], 2)
              for a in ("V13", "VD", "VT", "W12", "B02", "P00")}
        print(f"Phase {phase} post-cut exposure change d1 (pp): {d1}, d5 (pp): {d5}")
        k_gaps = {}
        for a in ("C02", "V13", "VD", "VT", "W12", "WP", "B02", "S06", "G01", "G02", "G03", "G06", "P00"):
            m_row = em_full.loc[(phase, a)]
            cagr_gap = 100 * (metrics.loc[(phase, a), "cagr"] - metrics.loc[(phase, m_row.matched), "cagr"])
            k_gaps[a] = (m_row.matched, round(cagr_gap, 2), round(m_row.mdd_gap_pp, 2))
        print(f"Phase {phase} vs exposure-matched K (matched, cagr_gap_pp, mdd_gap_pp):", k_gaps)


def plot_comparison(metrics):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    for name in ("Noto Sans CJK SC", "Noto Sans CJK JP", "WenQuanYi Zen Hei", "Microsoft YaHei"):
        if name in font_manager.get_font_names():
            plt.rcParams["font.family"] = name
            break
    fig, axes = plt.subplots(1, 2, figsize=(10.7, 4.7), sharex=True, sharey=True)
    blue, green, red, shade = "#426584", "#16644f", "#a6402c", "#e6f1ed"
    for phase, ax in enumerate(axes):
        b = metrics.loc[phase]
        x, y = 100 * b.full_mdd, 100 * b.cagr
        ax.fill_between([x.C05, x.C04], 2.8, y.C05, color=shade, linewidth=0)
        ax.fill_between([x.C04, 29], 2.8, y.C04, color=shade, linewidth=0)
        ax.plot([x.C05, x.C04, x.C04, 29], [y.C05, y.C05, y.C04, y.C04],
                color=green, alpha=.6, linewidth=1, linestyle="--")
        ax.scatter(x[DYNAMIC], y[DYNAMIC], color=blue, alpha=.82, s=24, zorder=3)
        ax.scatter(x[STATIC], y[STATIC], color=green, marker="s", s=43, zorder=4)
        ax.scatter(x.P00, y.P00, color=red, marker="D", s=44, zorder=4)
        ax.scatter(x[["C00", "C02"]], y[["C00", "C02"]], facecolor="white",
                   edgecolor="#384047", marker="^", s=42, zorder=3)
        labels = {"P00": (-3, 8), "C00": (5, 5), "C02": (5, 5), "C05": (-8, 8),
                  "C04": (6, -13), ("B01" if phase == 0 else "G01"): (5, 4)}
        for n, offset in labels.items():
            ax.annotate(n, (x[n], y[n]), xytext=offset, textcoords="offset points",
                        color=red if n == "P00" else "#253136", fontsize=9)
        ax.set(title=f"相位 {phase}", xlabel="全期最大回撤（%）", xlim=(14, 29), ylim=(2.8, 14.8))
        ax.set_xticks(range(14, 29, 2))
        ax.grid(axis="y", color="#a3b1ad", alpha=.24)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("费后年化收益（%）")
    handles = [Line2D([], [], color=c, marker=m, linestyle="none", label=s) for c, m, s in
               [(blue, "o", "22 个动态方案"), (green, "s", "C04 / C05 静态留现"),
                (red, "D", "P00 动态储备")]]
    handles.append(Patch(facecolor=shade, edgecolor=green, label="静态留现支配的区域"))
    fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False, fontsize=9)
    fig.tight_layout(rect=(0, .08, 1, 1))
    fig.savefig(HERE / "cash_pareto.png", dpi=170, facecolor="white")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--figure", action="store_true")
    parser.add_argument("--seat-tails", action="store_true", help="use local EP36 prices for the G01 seat check")
    args = parser.parse_args()
    metrics = pd.read_csv(RESULTS / "account_metrics.csv").set_index(["phase", "arm"])
    daily = pd.read_parquet(RESULTS / "daily_accounts.parquet")
    monthly = reconstruct(daily, metrics)
    pairs = pd.read_csv(RESULTS / "paired.csv").set_index(["phase", "arm", "control"])
    print(f"Verified net, CAGR, MDD, Calmar, exposure, cash, fill and costs for {len(metrics)} books.")
    target_cols = ["i", "signal_date", "target_eq"]
    reference = pd.read_parquet(RESULTS / "books/p0/P00/control.parquet", columns=target_cols)
    for phase in (0, 1):
        print(f"\nPhase {phase}")
        for arm in ("P00", "V13"):
            controls = RESULTS / f"books/p{phase}/{arm}/control.parquet"
            pd.testing.assert_frame_equal(reference, pd.read_parquet(controls, columns=target_cols))
        compare_arms(metrics.loc[phase])
        paired_returns(monthly[phase], pairs.loc[phase])
        reserve_flows(phase, metrics.loc[phase])
    business_diagnostics(metrics, daily)
    if args.seat_tails:
        seat_tails()
    if args.figure:
        plot_comparison(metrics)


if __name__ == "__main__":
    main()

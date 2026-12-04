"""Independent audit and supplementary dynamic diagnostics for the EP53 review.

Run from the repository root:
    topics/02_AFML_BIG_WINNER/.venv/bin/python -B topics/02_AFML_BIG_WINNER/experiments/reviews/ep53_defense_and_parking/recheck.py --figure
"""

import argparse
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
PENDING = HERE.parents[1] / "pending"
EP52_RES = PENDING / "52_spot_drawdown_controls/execution_r1/results"
EP53 = PENDING / "53_spot_defense_and_cash_allocation"
EP53_RES = EP53 / "execution_r1/results"
CAPITAL = 5_000_000.0
SAFE_CLOSE = pd.Timestamp("2026-09-18")
TROUGH_2022 = pd.Timestamp("2022-04-26")

NEW_ARMS = [
    "R5_CASH", "R5_BOND", "R5_MIX",
    "R10_CASH", "R10_BOND", "R10_MIX",
    "R10_FULL", "P_LEG", "P_SLEEVE",
]


def book_dir(arm: str, phase: int) -> Path:
    base = EP53_RES if arm in NEW_ARMS else EP52_RES
    return base / f"books/p{phase}/{arm}"


def load_daily(arm: str, phase: int) -> pd.DataFrame:
    df = pd.read_parquet(book_dir(arm, phase) / "daily.parquet").copy()
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date").sort_index()
    else:
        ref = pd.read_parquet(
            PENDING / "50_two_step_execution_and_shadow_book/followup_r1/results/F0/M2_liq_5000000_drift_daily.parquet",
            columns=["i", "date"],
        )
        mapping = dict(zip(ref["i"], pd.to_datetime(ref["date"])))
        df.index = pd.Index([mapping[int(x)] for x in df["i"]], name="date")
        df = df.sort_index()
    return df


def verify_manifests_and_tests() -> None:
    py = HERE.parents[2] / ".venv/bin/python"
    # Also verify each file named by the EP50 and EP52 delivery manifests.
    subprocess.run(
        [str(py), "-B", "code/verify_registration.py"],
        cwd=EP53,
        check=True,
    )
    subprocess.run(
        ["sha256sum", "--quiet", "--check", "delivery.sha256"],
        cwd=EP53 / "execution_r1",
        check=True,
    )
    subprocess.run(
        [str(py), "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", str(EP53 / "tests")],
        check=True,
    )
    manifest_lines = len((EP53 / "execution_r1/delivery.sha256").read_text().splitlines())
    reg_lines = len((EP53 / "registration.sha256").read_text().splitlines())
    print(f"[PASS] Manifests & tests verified: registration={reg_lines} entries, delivery={manifest_lines} files.")


def verify_accounts_and_invariants() -> dict[tuple[int, str], pd.Series]:
    metrics53 = pd.read_csv(EP53_RES / "account_metrics.csv").set_index(["phase", "arm"])
    metrics52 = pd.read_csv(EP52_RES / "account_metrics.csv").set_index(["phase", "arm"])
    segment_rows = pd.read_csv(EP53_RES / "segments.csv").query("period == 'seg2'").set_index(["phase", "arm"])
    arms_to_load = list(dict.fromkeys([*metrics53.index.get_level_values(1).unique(), "K084", "K085"]))
    monthly: dict[tuple[int, str], pd.Series] = {}

    for phase in (0, 1):
        # 1. Exact stock sub-ledger invariance across CASH / BOND / MIX
        for prefix in ("R5", "R10"):
            base_stock = pd.read_parquet(book_dir(f"{prefix}_CASH", phase) / "stock_daily.parquet")
            for asset in ("BOND", "MIX"):
                other_stock = pd.read_parquet(book_dir(f"{prefix}_{asset}", phase) / "stock_daily.parquet")
                pd.testing.assert_frame_equal(base_stock, other_stock, check_exact=True)

        # 2. Pre-trigger exact parity between R5_* and C04/F01/F04
        corridor = pd.read_parquet(book_dir("R5_CASH", phase) / "corridor.parquet")
        first_trigger_i = int(corridor.loc[corridor["trigger"].astype(bool), "i"].iloc[0])
        for cand, ctrl in [("R5_CASH", "C04"), ("R5_BOND", "F01"), ("R5_MIX", "F04")]:
            d_cand = load_daily(cand, phase)
            d_ctrl = load_daily(ctrl, phase)
            pre_cand = d_cand.loc[d_cand["i"] <= first_trigger_i, "nav"]
            pre_ctrl = d_ctrl.loc[d_ctrl["i"] <= first_trigger_i, "nav"]
            pd.testing.assert_index_equal(pre_cand.index, pre_ctrl.index)
            np.testing.assert_allclose(pre_cand.to_numpy(), pre_ctrl.to_numpy(), rtol=0, atol=1e-9)
        print(f"[PASS] Phase {phase} stock sub-ledger identity & pre-trigger parity up to session i={first_trigger_i} ({d_cand.loc[d_cand['i'] == first_trigger_i].index[0].date()}).")

        # 3. Reconstruct NAV metrics and monthly net returns
        for arm in arms_to_load:
            d = load_daily(arm, phase)
            assert len(d) == 1391 and d.index[0] == pd.Timestamp("2021-01-11") and d.index[-1] == pd.Timestamp("2026-10-12")
            path = np.r_[CAPITAL, d["nav"].to_numpy()]
            mdd = float((1.0 - path / np.maximum.accumulate(path)).max())
            years = (d.index[-1] - d.index[0]).days / 365.25
            cagr = float((path[-1] / CAPITAL) ** (1.0 / years) - 1.0)
            closes = d.iloc[:-1]
            ref_table = metrics53 if (phase, arm) in metrics53.index else metrics52
            ref = ref_table.loc[(phase, arm)]
            np.testing.assert_allclose(d["fee"].sum(), ref["fees"], rtol=0, atol=0.005)
            if "terminal_nav" in ref:
                np.testing.assert_allclose(path[-1], ref["terminal_nav"], rtol=0, atol=0.005)
            second = closes.loc["2025-03-03":"2026-10-09", "nav"]
            second_return = second.iloc[-1] / closes.at["2025-02-28", "nav"] - 1.0
            second_mdd = (1.0 - second / second.cummax()).max()
            np.testing.assert_allclose(second_mdd, ref["seg2_mdd"], rtol=0, atol=1e-10)
            if (phase, arm) in segment_rows.index:
                np.testing.assert_allclose(second_return, segment_rows.loc[(phase, arm), "net"], rtol=0, atol=1e-10)
            else:
                print(f"Phase {phase} {arm} supplementary second-segment return={second_return:.2%}, MDD={second_mdd:.2%}")
            np.testing.assert_allclose(
                [path[-1] / CAPITAL - 1.0, cagr, mdd, cagr / mdd, float((closes["stock_value"] / closes["nav"]).mean())],
                [float(ref["net"]), float(ref["cagr"]), float(ref["full_mdd"]), float(ref["calmar"]), float(ref["full_mean_stock"])],
                rtol=1e-11,
                atol=1e-10,
            )
            month_ends = closes["nav"].groupby(closes.index.to_period("M")).last()
            monthly[phase, arm] = month_ends.pct_change().loc["2021-02":"2026-09"]

    return monthly


def paired_summary(monthly: dict[tuple[int, str], pd.Series]) -> None:
    registered = pd.read_csv(EP53_RES / "paired.csv").set_index(["candidate", "control", "phase"])
    assert registered.index.is_unique and len(registered) == 42
    n_months = 68
    starts = np.random.default_rng(4601).integers(0, n_months - 2, size=(10_000, (n_months + 2) // 3))
    sample_idx = (starts[:, :, None] + np.arange(3)).reshape(len(starts), -1)[:, :n_months]

    def stats_for(cand: str, ctrl: str, phase: int) -> tuple[float, float, float, float, float]:
        difference = monthly[phase, cand] - monthly[phase, ctrl]
        assert difference.index.equals(pd.period_range("2021-02", "2026-09", freq="M"))
        gap = 10_000.0 * difference.to_numpy()
        assert np.isfinite(gap).all()
        ci_low, ci_high = np.quantile(gap[sample_idx].mean(axis=1), [0.025, 0.975])
        s_gap = np.sort(gap)
        drop3 = float(s_gap[:-3].mean())
        drop6 = float(s_gap[:-6].mean())
        return float(gap.mean()), float(ci_low), float(ci_high), drop3, drop6

    # Check all 42 registered rows
    for (cand, ctrl, phase), row in registered.iterrows():
        mean_bp, low_bp, high_bp, _, _ = stats_for(cand, ctrl, int(phase))
        np.testing.assert_allclose([mean_bp, low_bp, high_bp], [row["monthly_bp"], row["low_bp"], row["high_bp"]], atol=1e-9)
    print(f"[PASS] All {len(registered)} registered 68-month paired bootstrap rows verified.")

    print("\n=== SUPPLEMENTARY & KEY PAIRED COMPARISONS (68 Complete Months, bp/month) ===")
    extra_pairs = [
        ("R10_MIX", "R10_CASH"),
        ("R10_MIX", "R10_BOND"),
        ("R10_MIX", "R5_MIX"),
        ("P_LEG", "C04"),
        ("P_LEG", "P00"),
        ("P_LEG", "R5_CASH"),
        ("P_LEG", "R10_CASH"),
        ("P_LEG", "R10_BOND"),
        ("P_LEG", "R10_MIX"),
        ("P_LEG", "K084"),
        ("P_LEG", "K085"),
        ("P_SLEEVE", "P_LEG"),
    ]
    for cand, ctrl in extra_pairs:
        p0 = stats_for(cand, ctrl, 0)
        p1 = stats_for(cand, ctrl, 1)
        print(
            f"{cand:9s} - {ctrl:8s} | p0: {p0[0]:+6.2f} [{p0[1]:+6.2f}, {p0[2]:+6.2f}] (drop3={p0[3]:+6.2f}, drop6={p0[4]:+6.2f})"
            f" | p1: {p1[0]:+6.2f} [{p1[1]:+6.2f}, {p1[2]:+6.2f}] (drop3={p1[3]:+6.2f}, drop6={p1[4]:+6.2f})"
        )


def sleeve_snapshot(arm: str, phase: int, session: int) -> pd.DataFrame:
    """Capital booked to each sleeve plus reserve returns already assigned to it."""
    path = book_dir(arm, phase)
    only_session = [("i", "==", session)]
    sleeves = pd.read_parquet(path / "sleeves.parquet", filters=only_session).set_index("p", verify_integrity=True)
    sleeves = sleeves.sort_index()
    ridge_count = 10 if arm.startswith("R10_") else 5
    np.testing.assert_array_equal(sleeves.index, np.arange(ridge_count + 5))
    components = sleeves[["cash", "earmark", "receivable", "stock_value"]]
    assert components.notna().all().all()
    result = pd.DataFrame({"booked": components.sum(axis=1), "assigned_cny": 0.0})
    stock_nav = pd.read_parquet(path / "stock_daily.parquet", columns=["nav"], filters=only_session).nav.item()
    np.testing.assert_allclose(result.booked.sum(), stock_nav, rtol=0, atol=0.005)

    if arm in ("P_SLEEVE", "P_LEG"):
        locks = pd.read_parquet(path / "parking_locks.parquet", filters=only_session)
        balance = pd.read_parquet(path / "parking_balances.parquet", filters=only_session).iloc[0]
        assert locks.cents.sum() == balance.locked
        by_sleeve = locks.dropna(subset=["sleeve"])
        if arm == "P_SLEEVE":
            assert len(by_sleeve) == len(locks)
        else:
            assert by_sleeve.empty  # A leg claim receives a sleeve ID only upon payment.
        owner = by_sleeve.sleeve.astype(int) + ridge_count * by_sleeve.leg.eq("h5")
        assert by_sleeve.leg.isin(["ridge", "h5"]).all()
        assert owner.isin(result.index).all()
        assigned = by_sleeve.groupby(owner).cents.sum()
        result["assigned_cny"] = assigned.reindex(result.index, fill_value=0) / 100
        unassigned = balance.ridge + balance.h5
        leg_only = locks.loc[locks.sleeve.isna(), "cents"].sum()
        reconstructed = result.booked.sum() + result.assigned_cny.sum() + (unassigned + leg_only) / 100
        whole_nav = pd.read_parquet(path / "daily.parquet", columns=["nav"], filters=only_session).nav.item()
        np.testing.assert_allclose(reconstructed, whole_nav, rtol=0, atol=0.005)
    result["equity"] = result.booked + result.assigned_cny
    return result


def dynamic_dilution_and_sleeve_diagnostics() -> None:
    print("\n=== 400W ACTIVE EQUITY SUB-LEDGER VS 500W TOTAL ACCOUNT DILUTION ===")
    for phase in (0, 1):
        r10c = load_daily("R10_CASH", phase)
        stock_path = np.r_[4_000_000.0, (r10c["nav"] - 1_000_000.0).to_numpy()]
        stock_mdd = float((1.0 - stock_path / np.maximum.accumulate(stock_path)).max())
        years = (r10c.index[-1] - r10c.index[0]).days / 365.25
        stock_cagr = float((stock_path[-1] / 4_000_000.0) ** (1.0 / years) - 1.0)
        safe_nav = float(r10c.at[SAFE_CLOSE, "nav"])
        safe_active_share = (safe_nav - 1_000_000.0) / safe_nav
        scenario_loss = safe_active_share * stock_mdd
        print(
            f"Phase {phase} R10 400w-Stock-Subledger: Net={(stock_path[-1]/4e6 - 1)*100:.2f}%, "
            f"CAGR={stock_cagr*100:.2f}%, Standalone_MDD={stock_mdd*100:.2f}%, Calmar={stock_cagr/stock_mdd:.3f} | "
            f"2026-09-18 stock sub-account weight={safe_active_share:.2%}, "
            f"loss if the same sub-account decline repeats={scenario_loss:.2%}"
        )
        for arm in ("R10_CASH", "R10_BOND", "R10_MIX"):
            path = book_dir(arm, phase)
            whole = load_daily(arm, phase).set_index("i")
            stock = pd.read_parquet(path / "stock_daily.parquet").set_index("i")
            pd.testing.assert_index_equal(whole.index, stock.index)
            defense = pd.Series(1_000_000.0, index=whole.index)
            if arm != "R10_CASH":
                treasury = pd.read_parquet(path / "treasury.parquet").set_index("i")
                pd.testing.assert_index_equal(whole.index, treasury.index)
                defense = treasury.reserve_cash + treasury.fund_claims + treasury.fund_value
            np.testing.assert_allclose(stock.nav + defense, whole.nav, rtol=0, atol=0.005)
            i = int(r10c.at[SAFE_CLOSE, "i"])
            print(f"  {arm} at i={i}: defense NAV={defense.at[i]:,.2f}, weight={defense.at[i]/whole.nav.at[i]:.2%}, "
                  f"stock market weight={stock.stock_value.at[i]/whole.nav.at[i]:.2%}")

    print("\n=== DYNAMIC EXPOSURE, PATH RISK & SLEEVE DISPERSION ===")
    arms = ["R10_FULL", "R10_CASH", "R10_BOND", "R10_MIX", "R5_CASH", "R5_MIX", "P00", "P_LEG", "P_SLEEVE"]
    for phase in (0, 1):
        print(f"--- Phase {phase} ---")
        for arm in arms:
            d = load_daily(arm, phase)
            closes = d.iloc[:-1]
            rets = closes["nav"].pct_change().dropna()
            sharpe = float(rets.mean() / rets.std(ddof=1) * np.sqrt(252))
            downside = float(np.sqrt(np.mean(np.minimum(0.0, rets.to_numpy()) ** 2)) * np.sqrt(252))
            sortino = float((rets.mean() * 252) / downside)
            nv = np.r_[CAPITAL, closes["nav"].to_numpy()]
            dd = 1.0 - nv / np.maximum.accumulate(nv)
            ulcer = float(np.sqrt(np.mean(dd[1:] ** 2)))
            eq = closes["stock_value"] / closes["nav"]
            active = eq.iloc[10:].loc[:SAFE_CLOSE]
            print(
                f"{arm:9s} | Sharpe={sharpe:.3f} Sortino={sortino:.3f} Ulcer={ulcer*100:.2f}% | "
                f"StockWt: d10={eq.iloc[10]*100:5.1f}%, 2022-04-26={eq.at[TROUGH_2022]*100:5.1f}%, "
                f"2026-09-18={eq.at[SAFE_CLOSE]*100:5.1f}% [min={active.min()*100:4.1f}%, max={active.max()*100:4.1f}%]"
            )

    print(f"\n=== SLEEVE EQUITY INCLUDING OWNED CLAIMS AT {SAFE_CLOSE.date()} ===")
    for arm in ["R5_CASH", "R10_MIX", "P_LEG", "P_SLEEVE"]:
        for phase in (0, 1):
            d = load_daily(arm, phase)
            safe_i = int(d.at[SAFE_CLOSE, "i"])
            snap = sleeve_snapshot(arm, phase, safe_i)
            rs = 10 if arm.startswith("R10") else 5
            r_vals = snap.equity.iloc[:rs].to_numpy() / 1e4
            h_vals = snap.equity.iloc[rs:].to_numpy() / 1e4
            print(
                f"{arm:9s} p{phase} i={safe_i} assigned={snap.assigned_cny.sum():,.2f} CNY | "
                f"Ridge max/min={r_vals.max()/r_vals.min():5.2f}x {np.round(r_vals, 1).tolist()} "
                f"| H5 max/min={h_vals.max()/h_vals.min():5.2f}x {np.round(h_vals, 1).tolist()}"
            )


def verify_attribution() -> None:
    """Check the flow denominators and the P&L percentages used in the review."""
    scale = pd.read_csv(EP53_RES / "parent_scale.csv").set_index(["capital", "period"])
    for capital in (5_000_000, 20_000_000):
        orders = pd.read_parquet(EP53_RES / f"parent_{capital}_external.parquet",
                                 columns=["date", "planned_buy_cny", "actual_buy_cny", "lot_cny"])
        window = orders.loc[pd.to_datetime(orders.date).between("2021-02-19", "2022-04-26")]
        lot = window.lot_cny.sum()
        shortfall = (window.planned_buy_cny - window.actual_buy_cny).sum()
        row = scale.loc[capital, "common"]
        np.testing.assert_allclose([lot, shortfall], [row.lot_cny, row.net_unbought_cny], rtol=0, atol=0.005)
        np.testing.assert_allclose(lot / shortfall, row.lot_fraction_signed)
        print(f"Parent {capital:,}: lot rounding / signed buy shortfall = {lot:,.2f} / {shortfall:,.2f} = {lot/shortfall:.2%}")

    rates = pd.read_csv(EP53_RES / "parking_rates.csv").set_index(["arm", "phase", "metric"])
    for phase in (0, 1):
        lots = pd.read_parquet(EP53_RES / f"g01_lots_p{phase}.parquet", columns=["leg", "group", "pnl"])
        pnl = lots.loc[lots.leg.eq("h5")].groupby("group").pnl.sum()
        high_vol = pnl["high_vol_only"] + pnl["both"]
        vetoed = high_vol + pnl["sharp_fall_only"]
        print(f"Phase {phase} C00 H5 net P&L={pnl.sum():,.2f}, high volatility={high_vol/pnl.sum():.2%}, "
              f"all veto groups={vetoed/pnl.sum():.2%}")

        path = book_dir("P_LEG", phase)
        requests = pd.read_parquet(path / "parking_requests.parquet").set_index("request_id", verify_integrity=True)
        positive = requests.loc[requests.request.gt(0), "request"]
        deposits = pd.read_parquet(path / "parking_deposits.parquet")
        paid = deposits.loc[deposits.cents.gt(0)].groupby("request_id").cents.sum()
        assert paid.index.isin(positive.index).all()
        paid = paid.reindex(positive.index, fill_value=0)
        row = rates.loc["P_LEG", phase, "deposit"]
        np.testing.assert_allclose([paid.sum()/100, positive.sum()/100],
                                   [row.amount_cny, row.requested_cny], rtol=0, atol=0.005)
        np.testing.assert_allclose([paid.sum()/positive.sum(), (paid/positive).mean()], [row.weighted, row.day_mean])
        print(f"Phase {phase} P_LEG deposits / positive requests = {row.amount_cny:,.2f} / {row.requested_cny:,.2f} = "
              f"{row.weighted:.2%}, equal request-day mean={row.day_mean:.2%}")

    session = int(load_daily("P_LEG", 0).at[SAFE_CLOSE, "i"])
    trades = pd.read_parquet(book_dir("P_LEG", 0) / "flows.parquet",
                             filters=[("i", "==", session), ("p", "==", 5), ("clock", "==", "buy_close")])
    buys = trades.loc[trades.shares.gt(0)]
    print(f"P_LEG phase 0 H0 at {SAFE_CLOSE.date()}: {buys.j.nunique()} names bought, {buys.shares.sum():,} shares")
    p0 = load_daily("R10_MIX", 0)
    p1 = load_daily("R10_MIX", 1)
    pd.testing.assert_index_equal(p0.index, p1.index)
    spread = (p0.nav - p1.nav).abs() / CAPITAL
    print(f"R10_MIX absolute phase spread in cumulative returns: largest={spread.max():.3%} on "
          f"{spread.idxmax().date()}, terminal={spread.iloc[-1]:.3%}")

    # Corridor source-sleeve withholding asymmetry on R5_CASH vs natural drift C04
    c04_sleeves = pd.read_parquet(book_dir("C04", 0) / "sleeves.parquet", filters=[("i", "==", session)]).set_index("p", verify_integrity=True).sort_index()
    c04_equity = c04_sleeves[["cash", "earmark", "receivable", "stock_value"]].sum(axis=1)
    c04_nav = pd.read_parquet(book_dir("C04", 0) / "daily.parquet", columns=["nav"], filters=[("i", "==", session)]).nav.item()
    np.testing.assert_allclose(c04_equity.sum() + 1_000_000.0, c04_nav, rtol=0, atol=0.005)
    c04_h5 = c04_equity.iloc[5:].to_numpy() / 1e4
    r5_transfers = pd.read_parquet(book_dir("R5_CASH", 0) / "transfers.parquet")
    h5_withheld = (
        r5_transfers.loc[(r5_transfers.event == "withheld") & (r5_transfers.p >= 5)]
        .groupby("p")
        .cents.sum()
        .reindex(range(5, 10), fill_value=0)
        / 1e6
    )
    print(
        f"C04 p0 H5 sleeves at {SAFE_CLOSE.date()} (wan): {np.round(c04_h5, 2).tolist()} "
        f"(max/min={c04_h5.max()/c04_h5.min():.2f}x)"
    )
    print(
        f"R5_CASH p0 H5 corridor withheld total={h5_withheld.sum():.2f} wan, by sleeve p=5..9: "
        f"{np.round(h5_withheld.to_numpy(), 2).tolist()}"
    )


def draw_figure(out_path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.2), dpi=160)

    # Panel A: Stock market value as a fraction of total NAV, averaged over ten sessions.
    ax = axes[0]
    specs = [
        ("R10_CASH", "#4c72b0", "-", "R10_CASH"),
        ("R10_MIX", "#55a868", "-", "R10_MIX"),
        ("P_LEG", "#c44e52", "-", "P_LEG"),
        ("P_SLEEVE", "#dd8452", "--", "P_SLEEVE"),
    ]
    for arm, color, ls, label in specs:
        d = load_daily(arm, 0).loc[:SAFE_CLOSE]
        eq = 100.0 * (d["stock_value"] / d["nav"]).rolling(10).mean().iloc[10:]
        ax.plot(eq.index, eq, color=color, linestyle=ls, linewidth=1.6, label=label)
    ax.axvline(TROUGH_2022, color="#666666", linestyle=":", linewidth=1.0)
    ax.text(TROUGH_2022, 41, " 2022-04-26\n R10_CASH trough", fontsize=8.5, color="#444444")
    ax.set_title("A. Phase 0 Actual Stock Exposure (10-Session Mean, % of Total NAV)", fontsize=10.5, fontweight="bold")
    ax.set_ylabel("Stock Market Value / Total NAV (%)")
    ax.set_ylim(35, 102)
    ax.grid(True, alpha=0.25)
    ax.legend(loc="lower right", fontsize=8.2, frameon=True)

    # Panel B: Sleeve NAV distribution at 2026-09-18 safe close (Phase 0, Ridge 5 sleeves & H5 5 sleeves)
    ax2 = axes[1]
    safe_i = int(load_daily("P_LEG", 0).at[SAFE_CLOSE, "i"])
    compare = [("R5_CASH", "#8172b2"), ("P_LEG", "#c44e52"), ("P_SLEEVE", "#dd8452")]
    x = np.arange(10)
    width = 0.26
    for idx, (arm, color) in enumerate(compare):
        snap = sleeve_snapshot(arm, 0, safe_i)
        positions = x + (idx - 1) * width
        booked = snap.booked.to_numpy() / 1e4
        ax2.bar(positions, booked, width, color=color, alpha=0.88, label=arm)
        if snap.assigned_cny.any():
            ax2.bar(positions, snap.assigned_cny / 1e4, width, bottom=booked,
                    facecolor="white", edgecolor=color, hatch="////", label="Assigned, unpaid returns")
    ax2.axvline(4.5, color="#555555", linestyle="--", linewidth=1.0)
    ax2.set_xticks(x)
    ax2.set_xticklabels([f"R{k}" for k in range(5)] + [f"H{k}" for k in range(5)], fontsize=8.8)
    ax2.set_title("B. Phase 0 Sleeve Equity on 2026-09-18", fontsize=10.5, fontweight="bold")
    ax2.set_ylabel("Sleeve Total Equity (10,000 CNY)")
    ax2.grid(True, axis="y", alpha=0.25)
    ax2.legend(loc="upper right", fontsize=8.2, frameon=True)

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    print(f"[PASS] Saved figure -> {out_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--figure", action="store_true", help="generate diagnostic PNG plot")
    args = parser.parse_args()
    verify_manifests_and_tests()
    monthly = verify_accounts_and_invariants()
    paired_summary(monthly)
    dynamic_dilution_and_sleeve_diagnostics()
    verify_attribution()
    if args.figure:
        draw_figure(HERE / "dynamic_exposure_and_sleeves.png")


if __name__ == "__main__":
    main()

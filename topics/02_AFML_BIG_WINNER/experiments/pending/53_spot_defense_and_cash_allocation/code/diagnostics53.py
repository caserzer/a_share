"""Predeclared market windows, stock-friction measures and static-account parity checks."""

from pathlib import Path

import numpy as np
import pandas as pd


def quarter_windows(levels, first, last, edge_quarters, min_depth=0.08):
    """Use the pre-inception close as the first base. Cross-boundary windows are reported separately."""
    if not levels.index.is_monotonic_increasing or not levels.index.is_unique:
        raise ValueError("Expected a sorted, unique benchmark calendar")
    anchor = levels.loc[levels.index < pd.Timestamp(first)].tail(1)
    ordinary = levels.loc[first:last]
    path = pd.concat([anchor, ordinary])
    if len(anchor) != 1 or ordinary.empty or not np.isfinite(path).all() or (path <= 0).any():
        raise ValueError("Missing benchmark close or opening base")
    quarters, crossings = [], []
    previous = None
    previous_period = None
    for period, current in ordinary.groupby(ordinary.index.to_period("Q")):
        window = pd.concat([anchor, current])
        drawdown = 1 - window / window.cummax()
        trough = drawdown.idxmax()
        peak = window.loc[:trough]
        peak_day = peak[peak == peak.max()].index[-1]
        net = current.iloc[-1] / anchor.iloc[0] - 1
        # Compare price levels at the threshold, avoiding cancellation in 1 - low / high.
        deep = window[trough] <= (1 - min_depth) * window[peak_day]
        quarters.append(dict(quarter=str(period), partial=str(period) in edge_quarters,
                             net=net, mdd=drawdown.max(), peak=peak_day, trough=trough,
                             negative=net < 0, deep=deep))
        if previous is not None and previous_period != period - 1:
            raise ValueError("Missing benchmark quarter between adjacent windows")
        if previous is not None:
            high, low = previous.max(), current.min()
            if low <= (1 - min_depth) * high:
                peak_day = previous[previous == high].index[-1]
                crossings.append(dict(left=str(period - 1), right=str(period), peak=peak_day,
                                      trough=current.idxmin(), depth=1 - low / high,
                                      partial=bool({str(period - 1), str(period)} & set(edge_quarters))))
        previous, previous_period, anchor = current, period, current.tail(1)
    return pd.DataFrame(quarters), pd.DataFrame(crossings, columns=["left", "right", "peak", "trough", "depth", "partial"])


def stock_friction(sleeves, stock_daily, orders):
    """Compute stage-specific denominators on the same snapshots, excluding the defense account."""
    balance_fields = ["cash", "earmark", "receivable", "stock_value"]
    for table, fields in [(sleeves, ["i", *balance_fields]), (stock_daily, ["i", "matched", "plan", "min_triggers", "trades"]),
                          (orders, ["i", "clock", "reference", "plan", "filled"])]:
        if table[fields].isna().any().any():
            raise ValueError("Incomplete inputs to stock friction metrics")
    daily = stock_daily.set_index("i", verify_integrity=True).sort_index()
    stock = sleeves.groupby("i")[balance_fields].sum().sort_index()
    if daily.empty or not stock.index.equals(daily.index) or not orders.i.isin(daily.index).all():
        raise ValueError("Stock snapshots or orders are not on the requested calendar")
    nav = stock.sum(axis=1)
    if (nav <= 0).any():
        raise ValueError("Nonpositive stock NAV")
    buy = orders[orders.clock == "buy_close"]

    def ratio(numerator, denominator):
        return numerator / denominator if denominator > 0 else None

    return dict(stock_cash_rate=((stock.cash + stock.earmark) / nav).mean(),
                stock_all_plan_fill=ratio(daily.matched.sum(), daily.plan.sum()),
                stock_buy_plan_fill=ratio((buy.reference * buy.filled).sum(), (buy.reference * buy.plan).sum()),
                stock_min_commission_rate=ratio(daily.min_triggers.sum(), daily.trades.sum()))


def entry_lot_outcomes(events):
    """Reduce FIFO-attributed events to original entries. Cash P&L includes accrued rights exactly once."""
    key = ["phase", "leg", "sleeve", "instrument", "actual_buy_session"]
    required = [*key, "share_change_including_pending", "buy_cost_cents", "net_cashflow_cents", "unpriced_rights_change"]
    if events[required].isna().any().any():
        raise ValueError("Incomplete attributed event; retain it in the unattributed residual")
    lots = events.groupby(key, sort=True).agg(
        remaining_shares=("share_change_including_pending", "sum"), invested_cents=("buy_cost_cents", "sum"),
        net_cashflow_cents=("net_cashflow_cents", "sum"), unpriced_rights=("unpriced_rights_change", "sum"))
    if (lots.remaining_shares < 0).any() or (lots.invested_cents <= 0).any() or (lots.unpriced_rights < 0).any():
        raise ValueError("Unreconciled quantities or missing original entry cost")
    lots["closed"] = lots.remaining_shares.eq(0) & lots.unpriced_rights.eq(0)
    lots["closed_return"] = (lots.net_cashflow_cents / lots.invested_cents).where(lots.closed)
    return lots.reset_index()


def external_buy_lot_cny(eligible_buy, eligible_sell, legal_external_quantity, raw_price):
    """One raw-open order after cash feedback; legal quantity is the signed output of broker47.lots."""
    if not np.isfinite([eligible_buy, eligible_sell, raw_price]).all() or min(eligible_buy, eligible_sell) < 0 or raw_price <= 0:
        raise ValueError("External demand or raw price is unavailable")
    wanted = max(0., eligible_buy - eligible_sell)
    legal = max(0, legal_external_quantity)
    if legal > wanted + 1e-9:
        raise ValueError("Legal buy quantity exceeds the broker's net buy demand")
    return max(0., wanted - legal) * raw_price


# Numeric tolerances are not used for dates, quantities, counts, turnover instructions or fractional plans.
MONEY = {"nav", "cash", "earmark", "receivable", "stock_value", "etf_value", "fee"}
DAILY = ["i", "date", "nav", "cash", "receivable", "stock_value", "fee", "plan", "matched", "trades", "min_triggers"]
STOCK_TABLES = ("sleeves", "orders", "custody", "flows", "actions", "transfers", "budgets", "selections")


def compare_rows(left, right, label, through=None, money=()):
    def canonical(frame):
        frame = frame.copy() if through is None else frame.loc[frame.i <= through].copy()
        for col in set(frame.columns) & (MONEY | set(money)):
            frame[col] = (frame[col] * 100).round().astype("Int64")
        return frame.reset_index(drop=True)

    try:
        pd.testing.assert_frame_equal(canonical(left), canonical(right), check_exact=True, check_dtype=False)
    except AssertionError as exc:
        raise ValueError(f"{label} differs: {exc}") from exc


def assert_static_parity(variants, drift=None, *, calendar=None, cash_reserve=1_000_000):
    """Audit one schedule/phase. For R5, pass the three same-asset EP52 drift comparators."""
    assets = {"CASH", "BOND", "MIX"}
    if set(variants) != assets or (drift is not None and set(drift) != assets):
        raise ValueError("Expected the cash, bond and mixed accounts for this schedule/phase")
    anchor = variants["CASH"]
    if calendar is None:
        ep52 = Path(__file__).resolve().parents[2] / "52_spot_drawdown_controls/execution_r1/results/books"
        calendar = pd.read_parquet(ep52 / "p0/C00/daily.parquet", columns=["i", "date"])
    compare_rows(calendar[["i", "date"]], anchor["stock_daily"][["i", "date"]], "frozen stock calendar")
    base = anchor["stock_daily"][DAILY]
    for asset, new in variants.items():
        name = f"{asset} stock"
        compare_rows(calendar[["i", "date"]], new["daily"][["i", "date"]], f"{asset} whole calendar")
        compare_rows(base, new["stock_daily"][DAILY], name, money=("plan", "matched"))
        for table in (*STOCK_TABLES, "corridor", "corridor_tranches"):
            compare_rows(anchor[table], new[table], f"{name}/{table}")
        if drift is None:
            continue
        old = drift[asset]
        corridor = new["corridor"]
        compare_rows(calendar[["i"]], corridor[["i"]], f"{name}/corridor calendar")
        terminal = int(base.i.iloc[-1])
        ordinary = corridor.loc[corridor.i < terminal]
        total = ordinary.ridge_cents + ordinary.h5_cents
        outside = (100 * ordinary.h5_cents <= 25 * total) | (100 * ordinary.h5_cents >= 35 * total)
        touches = ordinary.loc[outside, "i"]
        issues = corridor.loc[corridor.trigger, "i"]
        end = int(touches.iloc[0]) if len(touches) else terminal
        if (int(issues.iloc[0]) if len(issues) else None) != (end if len(touches) else None):
            raise ValueError(f"{name}: first recorded instruction differs from first corridor touch")
        cols = DAILY if asset == "CASH" else [*DAILY, "etf_value"]
        compare_rows(new["daily"][cols], old["daily"][cols], f"{asset} whole before trigger", end, ("plan", "matched"))
        if asset == "CASH":
            stock = old["daily"][DAILY].copy()
            stock[["nav", "cash"]] -= cash_reserve
        else:
            stock = old["stock_daily"][DAILY]
            compare_rows(new["treasury_positions"], old["treasury_positions"], f"{asset}/fund holdings", end)
        compare_rows(new["stock_daily"][DAILY], stock, f"{name} before trigger", end, ("plan", "matched"))
        for table in STOCK_TABLES:
            compare_rows(new[table], old[table], f"{asset}/{table} before trigger", end)


def assert_continuous_prefix(extended, finite, cutoff="2026-09-18"):
    """Compare replay tables to their own finite-end reference, including the safe close."""
    ordinary = finite["daily"]
    date = pd.to_datetime(ordinary.date)
    end_rows = ordinary.loc[date.eq(pd.Timestamp(cutoff)), "i"]
    if len(end_rows) != 1 or not ordinary.i.is_unique or not date.is_monotonic_increasing:
        raise ValueError("Finite-end reference lacks an unambiguous safe close")
    cutoff_i = int(end_rows.iloc[0])
    required = {"daily", "corridor", *STOCK_TABLES}
    missing = required - finite.keys()
    if missing:
        raise ValueError(f"Incomplete reference ledgers: {sorted(missing)}")
    tables = required | {k for k, frame in finite.items() if "i" in frame.columns}
    for table in sorted(tables):
        compare_rows(extended[table], finite[table], f"continuous/{table}", cutoff_i,
                     money=("plan", "matched", "cash_error") if table in ("daily", "stock_daily") else ())

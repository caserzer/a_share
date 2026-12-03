"""Registered EP51 scenario keys, close decisions and past-only weekly widths."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from math import isfinite
from numbers import Integral, Real
from pathlib import Path
import sys
from typing import NamedTuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
EP48 = ROOT.parent / "48_ridge_alpha101_liquidity_fusion"
EP50 = ROOT.parent / "50_two_step_execution_and_shadow_book"
sys.path.insert(0, str(EP48 / "code"))
sys.path.insert(0, str(EP50 / "code"))
import followup50_contract as clock50  # noqa: E402
from followup_contract import CorridorTransferState, evaluate_corridor_close  # noqa: E402


class GridArm(NamedTuple):
    phase: int
    target_pct: int
    policy: str
    base_width_pp: int | None

    def canonical(self):
        if self.target_pct == 0:
            return GridArm(self.phase, 0, "drift", None)
        if self.policy == "adaptive" and self.base_width_pp == 0:
            return GridArm(self.phase, self.target_pct, "fixed", 0)
        return self


def grid() -> Iterator[GridArm]:
    for phase in (0, 1):
        for target in range(51):
            yield GridArm(phase, target, "drift", None)
            for policy in ("fixed", "adaptive"):
                for width in range(51):
                    yield GridArm(phase, target, policy, width)


class DiagnosticArm(NamedTuple):
    clock: str
    ridge_sleeves: int
    ridge_seats: str
    phase: int
    budget: str


def diagnostic_arms() -> Iterator[tuple[str, DiagnosticArm]]:
    for clock in ("raw_open", "C_2step_proxy"):
        for sleeves in (10, 5):
            for phase in range(10 // sleeves):
                for seats in ("pool_div_10", "15"):
                    yield "D1", DiagnosticArm(clock, sleeves, seats, phase, "R500")
        for phase in (0, 1):
            for budget in ("R500", "R350_cash150", "R350_H150"):
                yield "D2", DiagnosticArm(clock, 5, "15", phase, budget)


def h5_bounds(target_pct: int, width_pp: float) -> tuple[float, float]:
    """Return H5 trigger boundaries in percent of fund NAV."""
    if (
        isinstance(target_pct, bool)
        or not isinstance(target_pct, Integral)
        or not 0 <= target_pct <= 50
    ):
        raise ValueError("H5 target must be a whole percent from 0 to 50")
    if (
        isinstance(width_pp, bool)
        or not isinstance(width_pp, Real)
        or not isfinite(width_pp)
        or not 0 <= width_pp <= 50
    ):
        raise ValueError("H5 half-width must be finite and between 0 and 50 pp")
    return max(0.0, target_pct - width_pp), min(100.0, target_pct + width_pp)


def close_instruction(
    state: CorridorTransferState,
    ridge_cents: int,
    h5_cents: int,
    target_pct: int,
    width_pp: float,
) -> CorridorTransferState:
    """Ordinary close, with each leg's earmarks included in its NAV once."""
    lower, upper = h5_bounds(target_pct, width_pp)
    for value in (ridge_cents, h5_cents):
        if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
            raise ValueError("Leg NAV must be a nonnegative integer number of cents")
    if ridge_cents + h5_cents <= 0:
        raise ValueError("Fund NAV must be positive")
    if target_pct == 0:
        if (
            h5_cents
            or state.direction
            or state.remaining_cents
            or any(state.h5_earmarked_cents)
            or any(state.ridge_earmarked_cents)
        ):
            raise ValueError(
                "The Ridge-only control cannot carry H5 assets or transfers"
            )
        return state
    return evaluate_corridor_close(
        state,
        int(ridge_cents),
        int(h5_cents),
        lower_share=(100 - upper) / 100,
        upper_share=(100 - lower) / 100,
        target_share=(100 - target_pct) / 100,
    )


def corridor_leg_cents(cash, receivable, stock_value, earmark, ridge_sleeves):
    """Inputs are consecutive sleeve IDs in EP50 order, in CNY including sub-cents."""
    components = [
        np.asarray(a, dtype=np.float64)
        for a in (cash, receivable, stock_value, earmark)
    ]
    cash, claims, stock, idle = components
    if cash.ndim != 1 or any(
        a.shape != cash.shape or not np.isfinite(a).all() for a in components
    ):
        raise ValueError("Expected aligned, finite sleeve components")
    if not 1 <= ridge_sleeves <= len(cash):
        raise ValueError("Invalid Ridge sleeve count")
    wealth = cash + claims + stock + idle
    return round(wealth[:ridge_sleeves].sum() * 100), round(
        wealth[ridge_sleeves:].sum() * 100
    )


def new_instruction_day(old, new, withheld_cents, *, ordinary_close):
    """EP50 issue_event, from session opening state to final ordinary close."""
    if not 0 <= withheld_cents <= old.remaining_cents:
        raise ValueError("Withholding exceeds the prior instruction")
    return bool(
        ordinary_close
        and new.direction
        and (old.direction != new.direction or old.remaining_cents == withheld_cents)
    )


def frequency_activity(ordinary, initial_nav_cny):
    """Per-day contributions; shift the account's continuous NAV before slicing years."""
    cols = ordinary[["nav", "withheld_cents", "trigger"]]
    dates = cols.index
    if (
        not isinstance(dates, pd.DatetimeIndex)
        or dates.hasnans
        or not dates.is_unique
        or not dates.is_monotonic_increasing
        or not np.isfinite(initial_nav_cny)
        or initial_nav_cny <= 0
        or not np.isfinite(cols.nav).all()
        or (cols.nav <= 0).any()
        or not pd.api.types.is_bool_dtype(cols.trigger)
        or cols.trigger.isna().any()
        or not pd.api.types.is_integer_dtype(cols.withheld_cents)
        or cols.withheld_cents.isna().any()
        or (cols.withheld_cents < 0).any()
    ):
        raise ValueError("Invalid ordinary-close frequency ledger")
    previous = cols.nav.shift(1, fill_value=initial_nav_cny)
    return pd.DataFrame(
        {
            "trigger_days": cols.trigger.astype(int),
            "withheld_turnover": cols.withheld_cents / 100 / previous,
        },
        index=dates,
    )


def weekly_reference(ordinary_closes: pd.DataFrame) -> pd.DataFrame:
    """One multiplier per local exchange week, fixed before its first session."""
    dates = ordinary_closes.index
    if (
        not isinstance(dates, pd.DatetimeIndex)
        or dates.empty
        or dates.hasnans
        or not dates.is_unique
        or not dates.is_monotonic_increasing
    ):
        raise ValueError("Expected strictly ordered, unique ordinary-close dates")
    sessions = ordinary_closes["i"]
    if (
        not dates.is_normalized
        or not pd.api.types.is_integer_dtype(sessions)
        or sessions.isna().any()
        or not sessions.diff().iloc[1:].eq(1).all()
    ):
        raise ValueError("Missing or invalid reference exchange session")
    legs = ordinary_closes[["h5_nav", "ridge_nav"]]
    if (
        not np.isfinite(legs.to_numpy()).all()
        or (legs <= 0).any().any()
        or not ordinary_closes.net_to_ridge.eq(0).all()
    ):
        raise ValueError(
            "Reference needs positive finite NAVs and zero cross-leg flows"
        )
    returns = legs.pct_change(fill_method=None)
    spread = returns.h5_nav - returns.ridge_nav
    if not np.isfinite(spread.iloc[1:]).all():
        raise ValueError("Nonfinite reference return")

    # shift(1) makes the first session of every week use the previous exchange close.
    def prior_std(length):
        history = spread.rolling(length)
        return history.std(ddof=1).mask(history.max().eq(history.min()), 0.0).shift(1)

    short = prior_std(20)
    long = prior_std(120)
    ratio = short.div(long.where(long.gt(0)))
    available = pd.Series(np.arange(len(dates)), index=dates).gt(120)
    if (
        not np.isfinite(long[available]).all()
        or not np.isfinite(ratio[available & long.gt(0)]).all()
    ):
        raise ValueError("Invalid post-warmup volatility")
    table = pd.DataFrame(
        {
            "asof_close": dates.to_series().shift(1),
            "sigma20": short,
            "sigma120": long,
            "multiplier": ratio.where(available & long.gt(0), 1.0),
            "reason": np.select(
                [~available, long.eq(0)], ["warmup", "flat_long"], default="estimated"
            ),
        }
    )
    return table.loc[~dates.to_period("W-SUN").duplicated()]


def adaptive_width(base_width_pp: int, multiplier: float) -> float:
    h5_bounds(0, base_width_pp)
    if not isfinite(multiplier) or multiplier < 0:
        raise ValueError("Weekly multiplier must be finite and nonnegative")
    return min(50.0, base_width_pp * multiplier)


def frequency_matched_width(
    fixed_full_year: pd.DataFrame, adaptive_days: int, adaptive_turnover: float
) -> int:
    """Select from all widths using only the previous complete year's activity."""
    if sorted(fixed_full_year.index) != list(range(51)):
        raise ValueError("Expected one completed fixed account per width")
    activity = fixed_full_year[["trigger_days", "withheld_turnover"]]
    if (
        not np.isfinite(activity.to_numpy()).all()
        or (activity < 0).any().any()
        or activity.trigger_days.mod(1).ne(0).any()
    ):
        raise ValueError("Invalid fixed-account activity")
    if (
        isinstance(adaptive_days, bool)
        or not isinstance(adaptive_days, Integral)
        or adaptive_days < 0
        or not isfinite(adaptive_turnover)
        or adaptive_turnover < 0
    ):
        raise ValueError("Invalid adaptive-account activity")
    return min(
        activity.index,
        key=lambda b: (
            abs(activity.at[b, "trigger_days"] - adaptive_days),
            abs(activity.at[b, "withheld_turnover"] - adaptive_turnover),
            abs(b - 5),
            b,
        ),
    )


def stock_limit_cents(
    parent_prev_stock: int, parent_prev_nav: int, nav_at_freeze: int
) -> int:
    """Total marked stock allowed at this clock, all inputs in cents."""
    for amount in (parent_prev_stock, parent_prev_nav, nav_at_freeze):
        if isinstance(amount, bool) or not isinstance(amount, Integral) or amount < 0:
            raise ValueError("Cap inputs must be nonnegative integer cents")
    if (
        parent_prev_nav <= 0
        or parent_prev_stock > parent_prev_nav
        or nav_at_freeze <= 0
    ):
        raise ValueError("Invalid prior parent exposure or current fund NAV")
    return int(nav_at_freeze) * int(parent_prev_stock) // int(parent_prev_nav)


def buy_headroom_cents(
    parent_prev_stock: int,
    parent_prev_nav: int,
    nav_at_freeze: int,
    retained_stock: int,
) -> int:
    """Additional principal after retained stock, distinct from the total stock limit."""
    if (
        isinstance(retained_stock, bool)
        or not isinstance(retained_stock, Integral)
        or retained_stock < 0
    ):
        raise ValueError("Retained stock must be nonnegative integer cents")
    return max(
        0,
        stock_limit_cents(parent_prev_stock, parent_prev_nav, nav_at_freeze)
        - int(retained_stock),
    )


# Only the 20 D3 pairs use this discrete common scale, independently of the H5 grid.
BUY_SCALE_PCTS = range(100, -1, -1)


@dataclass(frozen=True)
class CapDecision:
    scale_pct: int
    limit_cents: int
    native_stock_cents: int
    selected_stock_cents: int
    eligible_buy_principal_cents: int
    selected_buy_principal_cents: int

    @property
    def passive_excess_cents(self):
        return max(0, self.selected_stock_cents - self.limit_cents)

    @property
    def unused_cents(self):
        return max(0, self.limit_cents - self.selected_stock_cents)


class RawCapResult(NamedTuple):
    clearing: tuple
    decision: CapDecision
    preview_sold_by_security: dict | None
    selected_sold_by_security: dict


def clear_capped_raw_open(
    clear,
    intents,
    pos,
    cash,
    px,
    buy,
    sell,
    star,
    date,
    symbols,
    *,
    signal_inventory,
    pending,
    limit_cents,
):
    """Pass the book's native base-fee clear and targets() intents. Book only the returned clearing."""
    from broker47 import Gap

    if (
        isinstance(limit_cents, bool)
        or not isinstance(limit_cents, Integral)
        or limit_cents < 0
    ):
        raise ValueError("Invalid frozen stock limit")
    if (
        signal_inventory.shape != pos.shape
        or pending.shape != pos.shape
        or (signal_inventory < 0).any()
        or (pos < 0).any()
        or (pending < 0).any()
    ):
        raise ValueError("Incompatible custody snapshots")
    capped = {
        j: np.maximum(v, -np.minimum(pos[:, j], signal_inventory[:, j]))
        for j, v in intents.items()
    }
    custody = (pos + pending).sum(axis=0)

    def run(request):
        return clear(request, pos, cash, px, buy, sell, star, date, symbols)

    def stock_value(fills):
        qty = custody.copy()
        for j, (_, external, _, _) in fills.items():
            qty[j] += int(external.sum())
        marked = qty != 0
        if (
            (qty < 0).any()
            or not np.isfinite(px[marked]).all()
            or (px[marked] <= 0).any()
        ):
            raise ValueError("Missing frozen opening mark or negative inventory")
        return round(float(np.dot(qty[marked], px[marked])) * 100)

    def seller_outflow(fills):
        return {
            j: int((-flow).clip(min=0).sum())
            for j, (flow, _, _, _) in fills.items()
            if (flow < 0).any()
        }

    native = run(capped)
    native_stock = stock_value(native[1])
    # The native cash feedback has already rationed each buyer. Original negatives,
    # including retained-seat reductions, go into every trial without scaling.
    # A zero-cash sleeve can retain fractional unfilled wants in the native
    # feedback output. A sleeve with neither spendable cash nor purchases funded
    # by actual sales has no allocation in a binding trial.
    funded_sleeve = native[0] > 0
    for flow, _, _, _ in native[1].values():
        funded_sleeve |= flow > 0
    buys = {
        j: np.where(funded_sleeve, v.clip(min=0), 0.0)
        for j, v in native[2].items()
        if buy[j] and (v > 0).any()
    }
    negatives = {j: v.clip(max=0) for j, v in capped.items()}

    def buy_principal(deltas):
        return round(
            100
            * sum(
                v.clip(min=0).sum() * px[j]
                for j, v in deltas.items()
                if buy[j] and (v > 0).any()
            )
        )

    eligible = buy_principal(buys)

    def result(trial, pct, value, preview):
        selected = eligible if pct == 100 else buy_principal(trial[2])
        audit = CapDecision(pct, limit_cents, native_stock, value, eligible, selected)
        return RawCapResult(trial, audit, preview, seller_outflow(trial[1]))

    # Sale-only and scaled trials are independent counterfactuals; no proceeds carry over.
    # A residual sale smaller than its minimum fee can be unfundable on one trial.
    def try_run(request):
        try:
            return run(request)
        except Gap as error:
            if str(error) != "unfunded minimum fee on residual sale":
                raise
            return None

    sale_only = try_run(negatives)
    preview = None if sale_only is None else seller_outflow(sale_only[1])
    if native_stock <= limit_cents:
        return result(native, 100, native_stock, preview)
    if sale_only is not None:
        retained = stock_value(sale_only[1])
        if retained > limit_cents:
            return result(sale_only, 0, retained, preview)
    for pct in BUY_SCALE_PCTS[1:-1]:
        request = {
            j: v + buys[j] * (pct / 100) if j in buys else v
            for j, v in negatives.items()
        }
        trial = try_run(request)
        if trial is not None:
            value = stock_value(trial[1])
            if value <= limit_cents:
                return result(trial, pct, value, preview)
    if sale_only is None:
        raise Gap("D3 has no fundable clearing within the frozen stock limit")
    return result(sale_only, 0, retained, preview)


def freeze_capped_proxy_buys(
    native,
    confirmed_cash_cents,
    *,
    post_sell_holdings,
    pending_holdings,
    close_cents,
    limit_cents,
    star_mask,
):
    """Cap the funded Step-2 order book before settlement, using only the freeze snapshot."""
    amounts = (*confirmed_cash_cents, limit_cents)
    if (
        len(confirmed_cash_cents) != len(native.reserved_cents)
        or any(
            isinstance(x, bool) or not isinstance(x, Integral) or x < 0 for x in amounts
        )
        or any(
            r > c
            for r, c in zip(native.reserved_cents, confirmed_cash_cents, strict=True)
        )
    ):
        raise ValueError("Invalid Step-2 confirmed cash or stock limit")
    zeros = (0,) * len(confirmed_cash_cents)
    retained_stock_cents = sum(
        clock50._sleeve_equity(
            zeros, zeros, post_sell_holdings, pending_holdings, close_cents
        )
    )
    if any(
        close_cents.get(o.security) != native.plan_ref_cents[o.security]
        for o in native.orders
    ):
        raise ValueError("Step-2 proxy references must match the frozen closing marks")
    v1 = clock50._v1()

    def principal(orders, *, protected):
        return sum(
            sum(o.external_by_sleeve)
            * (o.buy_limit_cents if protected else native.plan_ref_cents[o.security])
            for o in orders
        )

    native_stock = retained_stock_cents + principal(native.orders, protected=False)
    eligible = principal(native.orders, protected=True)

    def result(frozen, pct, value, reserved_principal):
        return frozen, CapDecision(
            pct, limit_cents, native_stock, value, eligible, reserved_principal
        )

    if native_stock <= limit_cents:
        return result(native, 100, native_stock, eligible)
    if retained_stock_cents > limit_cents:
        stopped = replace(native, orders=(), reserved_cents=zeros)
        return result(stopped, 0, retained_stock_cents, 0)
    headroom = max(0, limit_cents - retained_stock_cents)
    for pct in BUY_SCALE_PCTS[1:]:
        orders = []
        reserves = [0] * len(confirmed_cash_cents)
        for o in native.orders:
            weights = o.external_by_sleeve
            qty = v1._legal_buy_shares(sum(weights) * pct // 100, star_mask[o.security])
            if qty:
                allocation = tuple(v1._allocate(qty, weights))
                orders.append(replace(o, external_by_sleeve=allocation))
                needed = v1._buy_order_reserve(
                    allocation,
                    o.buy_limit_cents,
                    native.trade_date,
                    native.commission_rate,
                )
                reserves = [a + b for a, b in zip(reserves, needed, strict=True)]
        protected = principal(orders, protected=True)
        value = retained_stock_cents + principal(orders, protected=False)
        if protected > headroom or any(
            r > c for r, c in zip(reserves, confirmed_cash_cents, strict=True)
        ):
            continue
        if value <= limit_cents:
            frozen = replace(
                native, orders=tuple(orders), reserved_cents=tuple(reserves)
            )
            return result(frozen, pct, value, protected)
    raise AssertionError("Zero buy principal must be admissible")

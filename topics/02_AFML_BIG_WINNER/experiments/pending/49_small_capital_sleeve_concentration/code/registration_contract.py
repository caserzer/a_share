"""Reference operations for the EP49 small-capital sleeve concentration & top-up contract."""

from dataclasses import dataclass
from datetime import date
from numbers import Integral, Real
from collections.abc import Mapping
from decimal import Decimal, ROUND_HALF_UP
from math import ceil, floor, isfinite
from typing import Callable
import numpy as np


def active_sleeve_for_session(
    session_idx: int,
    segment_start_idx: int,
    segment_end_idx: int,
    *,
    hold_sessions: int,
    sleeves: int,
    phase_offset: int = 0,
) -> int | None:
    """Return active sleeve index p in [0, sleeves) on rotation session, else None."""
    if sleeves <= 0 or hold_sessions <= 0 or hold_sessions % sleeves != 0:
        raise ValueError("hold_sessions must be a positive multiple of sleeves")
    stride = hold_sessions // sleeves
    if not (0 <= phase_offset < stride):
        raise ValueError(f"phase_offset must lie in [0, {stride})")
    if (
        session_idx < segment_start_idx + phase_offset
        or session_idx + hold_sessions > segment_end_idx
    ):
        return None
    rel = session_idx - segment_start_idx - phase_offset
    if rel % stride != 0:
        return None
    return (rel // stride) % sleeves


def _integer(value):
    return isinstance(value, Integral) and not isinstance(value, bool)


def _finite(value):
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def _cash_snapshot(amounts):
    if not len(amounts) or any(not _integer(v) or v < 0 for v in amounts):
        raise ValueError("Expected nonnegative integer cents per sleeve")
    return tuple(int(v) for v in amounts)


def broker_fee_cents(value_cents, trade_date, *, buy, commission_rate=0.0003):
    """Round each broker/statutory charge on the external net order to one cent."""
    if value_cents <= 0:
        return 0

    def charge(rate):
        return int(
            (Decimal(int(value_cents)) * Decimal(str(rate))).to_integral_value(
                rounding=ROUND_HALF_UP
            )
        )

    commission = max(500, charge(commission_rate))
    transfer = charge("0.00002" if trade_date < "2022-04-29" else "0.00001")
    stamp = 0 if buy else charge("0.001" if trade_date < "2023-08-28" else "0.0005")
    return commission + transfer + stamp


def default_buy_fee_cents(value_cents, trade_date, *, commission_rate=0.0003):
    return broker_fee_cents(
        value_cents, trade_date, buy=True, commission_rate=commission_rate
    )


def min_legal_lot_shares(star: bool) -> int:
    return 200 if star else 100


def select_buffered_with_affordable_sub(
    ordered_candidates: list[int],
    *,
    held_in_sleeve: set[int],
    seats_k: int,
    keep_bound: int,
    eligible_mask: dict[int, bool],
    close_price_cents: dict[int, int],
    star_mask: dict[int, bool],
    sleeve_close_equity_cents: int,
    trade_date: str,
    enable_sub: bool = True,
    cap_multiple: float = 2.0,
    buy_fee_fn: Callable[[int, str], int] = default_buy_fee_cents,
) -> tuple[list[int], list[int]]:
    """Select up to K candidates, substituting unheld names whose minimum lot exceeds w_max * equity."""
    if seats_k <= 0:
        return [], []
    cap_cents = int(
        np.floor((cap_multiple / seats_k) * sleeve_close_equity_cents + 1e-9)
    )
    kept = [
        j
        for j in ordered_candidates[:keep_bound]
        if j in held_in_sleeve and eligible_mask.get(j, False)
    ][:seats_k]
    kept_set = set(kept)

    added: list[int] = []
    skipped_unaffordable: list[int] = []
    for j in ordered_candidates:
        if len(kept) + len(added) >= seats_k:
            break
        if j in kept_set or not eligible_mask.get(j, False):
            continue
        if enable_sub and j not in held_in_sleeve:
            px = close_price_cents.get(j, 0)
            if px <= 0:
                skipped_unaffordable.append(j)
                continue
            lot_val = min_legal_lot_shares(bool(star_mask.get(j, False))) * px
            if lot_val + buy_fee_fn(lot_val, trade_date) > cap_cents:
                skipped_unaffordable.append(j)
                continue
        added.append(j)
    return kept + added, skipped_unaffordable


@dataclass(frozen=True)
class TopupSeat:
    sleeve: int
    security: int
    channel_rank: int
    ideal_cents: int
    cap_cents: int


@dataclass(frozen=True)
class SecurityOrder:
    security: int
    limit_cents: int
    closing_inventory: tuple[int, ...]
    crossed: tuple[int, ...]  # Signed internal shares, separately frozen.
    external: tuple[int, ...]  # Signed per-sleeve allocations of one broker order.


@dataclass(frozen=True)
class FrozenOrders:
    signal_date: str
    trade_date: str
    commission_rate: float
    orders: tuple[SecurityOrder, ...]
    reserved_cents: tuple[int, ...]


@dataclass(frozen=True)
class BrokerFill:
    flows: dict[tuple[int, int], int]
    external_shares: dict[int, int]
    fees_cents: dict[int, int]
    cash_cents: tuple[int, ...]


def _allocate(quantity, weights):
    """EP47 largest remainders, with ascending sleeve index on a tie."""
    if not quantity:
        return [0] * len(weights)
    total = sum(weights)
    parts = [quantity * w / total for w in weights]
    shares = [floor(x) for x in parts]
    priority = sorted(range(len(parts)), key=lambda i: (shares[i] - parts[i], i))
    for i in priority[: quantity - sum(shares)]:
        shares[i] += 1
    return shares


def _broker_order(j, demand, inventory, limit, star):
    buys = [max(0, q) for q in demand]
    sells = [min(h, max(0, -q)) for q, h in zip(demand, inventory)]
    crossed = floor(min(sum(buys), sum(sells)) + 1e-9)
    crossed_buy = _allocate(crossed, buys)
    crossed_sell = _allocate(crossed, sells)
    net = sum(buys) - sum(sells)
    qty = floor(abs(net) + 1e-9)
    if net < 0 and qty == sum(inventory):
        pass  # A full broker-account liquidation may include an odd lot.
    elif star:
        qty = qty if qty >= 200 else 0
    else:
        qty = qty // 100 * 100
    direction = 1 if net >= 0 else -1
    same_side, already_crossed = (
        (buys, crossed_buy) if net >= 0 else (sells, crossed_sell)
    )
    residual = [max(0, q - x) for q, x in zip(same_side, already_crossed)]
    external = tuple(direction * x for x in _allocate(qty, residual))
    return SecurityOrder(
        j,
        limit,
        inventory,
        tuple(x - y for x, y in zip(crossed_buy, crossed_sell)),
        external,
    )


def _order_reserve(order, trade_date, commission_rate):
    """Per-sleeve cash needed even when every other order's sale proceeds vanish."""
    external_qty = abs(sum(order.external))
    value = external_qty * order.limit_cents
    fee = broker_fee_cents(
        value, trade_date, buy=sum(order.external) > 0, commission_rate=commission_rate
    )
    reserve = []
    for internal, external in zip(order.crossed, order.external):
        # Largest-remainder fee shares never exceed their exact pro-rata ceiling.
        max_fee = (
            (fee * abs(external) + external_qty - 1) // external_qty
            if external_qty
            else 0
        )
        internal_buy = max(0, internal) * order.limit_cents
        # A dust sale may itself cost more than its proceeds.
        reserve.append(internal_buy + max(0, external * order.limit_cents + max_fee))
    return reserve


def freeze_close_orders(
    *,
    base_demands,
    close_holdings,
    settled_cash_cents,
    close_price_cents,
    star_mask,
    instrument_code,
    signal_date,
    trade_date,
    topup_seats=(),
    commission_rate=0.0003,
):
    """Seal EP49 continuous signed sleeve demands using only the signal-close snapshot.

    Keys in base_demands and close_holdings are (sleeve index, security). Cash
    excludes receivables and proceeds of every order in this auction. Empty
    topup_seats selects the sealed control. Include all eligible/locked holdings
    in the snapshot, and all selected seats (with their original channel ranks)
    when enabling the top-up. trade_date is the known next trading session.
    """
    cash = _cash_snapshot(settled_cash_cents)
    n = len(cash)
    seats = tuple(topup_seats)
    if date.fromisoformat(signal_date) >= date.fromisoformat(trade_date):
        raise ValueError("Orders must be frozen before their trade date")
    if not _finite(commission_rate) or commission_rate < 0:
        raise ValueError("Invalid broker commission rate")
    want = dict(base_demands)
    keys = set(want) | set(close_holdings) | {(s.sleeve, s.security) for s in seats}
    if any(not _integer(p) or not 0 <= p < n for p, _ in keys) or not all(
        _finite(q) for q in want.values()
    ):
        raise ValueError("Invalid sleeve or nonfinite demand")
    securities = sorted(
        {j for _, j in want} | {s.security for s in seats},
        key=instrument_code.__getitem__,
    )
    seat_keys = [(s.sleeve, s.security) for s in seats]
    if len(set(seat_keys)) != len(seats) or any(
        not _integer(s.channel_rank)
        or s.channel_rank <= 0
        or not _integer(s.ideal_cents)
        or s.ideal_cents < 0
        or not _integer(s.cap_cents)
        or s.cap_cents < 0
        for s in seats
    ):
        raise ValueError("Invalid or duplicated top-up seat")
    if any(
        not _integer(close_price_cents.get(j)) or close_price_cents[j] <= 0
        for j in securities
    ):
        raise ValueError("Unpriced signal-close order")
    if any(not _integer(q) or q < 0 for q in close_holdings.values()):
        raise ValueError("Invalid closing inventory")
    inventory = {
        j: tuple(int(close_holdings.get((p, j), 0)) for p in range(n))
        for j in securities
    }

    def order_for(j, demands):
        return _broker_order(
            j,
            [demands.get((p, j), 0) for p in range(n)],
            inventory[j],
            int(close_price_cents[j]),
            star_mask.get(j, False),
        )

    def reserves(orders):
        result = [0] * n
        for order in orders.values():
            for p, cost in enumerate(
                _order_reserve(order, trade_date, commission_rate)
            ):
                result[p] += cost
        return result

    orders = {j: order_for(j, want) for j in securities}
    reserved = reserves(orders)
    # Repair unfunded base orders at the signal close in a fixed order.
    # Within the lowest-index unfunded sleeve trim ascending security code first.
    while any(cost > limit for cost, limit in zip(reserved, cash)):
        p = next(i for i in range(n) if reserved[i] > cash[i])
        j = next(
            j
            for j in securities
            if _order_reserve(orders[j], trade_date, commission_rate)[p] > 0
        )
        key = (p, j)
        if want[key] > 0:
            cut = max(1, ceil((reserved[p] - cash[p]) / close_price_cents[j]))
            want[key] = max(0, want[key] - cut)
        else:
            want[key] = 0  # Reject an unfunded negative-net-proceeds odd-lot sale.
        orders[j] = order_for(j, want)
        reserved = reserves(orders)

    def projected(order, p):
        return order.closing_inventory[p] + order.crossed[p] + order.external[p]

    while True:

        def priority(s):
            gap = (
                s.ideal_cents
                - projected(orders[s.security], s.sleeve)
                * close_price_cents[s.security]
            )
            return gap, -s.channel_rank, instrument_code[s.security], -s.sleeve

        for seat in sorted(seats, key=priority, reverse=True):
            p, j = seat.sleeve, seat.security
            if priority(seat)[0] <= 0:
                continue
            key = (p, j)
            old_qty = projected(orders[j], p)
            old_reserve = _order_reserve(orders[j], trade_date, commission_rate)
            # Try a pooled 100-share increment; if it cannot execute at all on
            # STAR, try 200. The broker determines legality from its signed net.
            for step in (100, 200) if star_mask.get(j, False) else (100,):
                trial = dict(want)
                trial[key] = trial.get(key, 0) + step
                order = order_for(j, trial)
                if projected(order, p) <= old_qty:
                    continue
                if any(
                    s.security == j
                    and projected(order, s.sleeve) > projected(orders[j], s.sleeve)
                    and projected(order, s.sleeve) * order.limit_cents > s.cap_cents
                    for s in seats
                ):
                    continue
                new_reserve = _order_reserve(order, trade_date, commission_rate)
                required = [
                    r - a + b for r, a, b in zip(reserved, old_reserve, new_reserve)
                ]
                if all(r <= c for r, c in zip(required, cash)):
                    want, orders[j], reserved = trial, order, required
                    break
            else:
                continue
            break
        else:
            break
    return FrozenOrders(
        signal_date,
        trade_date,
        commission_rate,
        tuple(orders.values()),
        tuple(reserved),
    )


def settle_frozen_open(
    frozen,
    *,
    opening_cash_cents,
    opening_holdings,
    open_price_cents,
    can_buy,
    can_sell,
    auction_date,
):
    """Match only pre-funded, frozen internal and external orders. Cancel all remainders."""
    if auction_date != frozen.trade_date:
        raise ValueError(
            "Frozen order is only valid for its designated opening auction"
        )
    if any(not _integer(v) or v < 0 for v in opening_holdings.values()):
        raise ValueError("Invalid opening inventory")
    cash = list(_cash_snapshot(opening_cash_cents))
    if len(cash) != len(frozen.reserved_cents) or any(
        x < r for x, r in zip(cash, frozen.reserved_cents)
    ):
        raise ValueError("Frozen cash reservation impaired before the auction")
    flows, external, fees = {}, {}, {}
    for order in frozen.orders:
        j = order.security
        px = open_price_cents.get(j)
        if not _integer(px) or px <= 0:
            raise ValueError("Unpriced auction makes this account segment ineligible")
        px = int(px)
        if any(
            opening_holdings.get((p, j), 0) != q
            for p, q in enumerate(order.closing_inventory)
        ):
            # Cancel stale quantities, e.g. when an overnight split changed inventory.
            external[j] = fees[j] = 0
            continue
        can_buy_j, can_sell_j = can_buy.get(j, False), can_sell.get(j, False)
        if not all(isinstance(x, (bool, np.bool_)) for x in (can_buy_j, can_sell_j)):
            raise ValueError("Unknown opening tradability")
        buy_ok = can_buy_j and px <= order.limit_cents
        sell_ok = can_sell_j and px >= order.limit_cents
        net = sum(order.external)
        execute = buy_ok if net > 0 else sell_ok
        net = net if execute else 0
        fee = broker_fee_cents(
            abs(net) * px,
            frozen.trade_date,
            buy=net > 0,
            commission_rate=frozen.commission_rate,
        )
        allocations = _allocate(fee, [abs(q) for q in order.external])
        for p, (crossed, ext, cost) in enumerate(
            zip(order.crossed, order.external, allocations)
        ):
            q = (crossed if buy_ok and sell_ok else 0) + (ext if execute else 0)
            flows[p, j] = q
            cash[p] -= q * px + cost
        external[j], fees[j] = net, fee
    if min(cash) < 0:
        raise ArithmeticError("Broken frozen-order cash reservation")
    return BrokerFill(flows, external, fees, tuple(cash))


@dataclass(frozen=True)
class OrderAudit:
    plan: float
    tradable: float
    after_cash: float
    filled: float
    off_plan_signed: float
    topup_off_plan_delta_signed: float
    topup_overfill: float


def audit_net_order(
    plan_shares,
    tradable_shares,
    cash_shares,
    filled_shares,
    price,
    *,
    same_state_base_external_shares,
) -> OrderAudit:
    """EP48-compatible order stage audit guaranteeing top-up cannot inflate fill_ratio_total."""
    fields = (
        plan_shares,
        tradable_shares,
        cash_shares,
        filled_shares,
        price,
        same_state_base_external_shares,
    )
    if not all(x is not None and isfinite(x) for x in fields) or price <= 0:
        raise ValueError("Unpriced or missing order stage makes the segment ineligible")
    direction = np.sign(plan_shares)

    def match(shares, limit):
        return min(limit, max(0.0, direction * shares * price))

    plan = abs(plan_shares) * price
    tradable = match(tradable_shares, plan)
    after_cash = match(cash_shares, tradable)
    filled = match(filled_shares, tradable)
    off_plan_signed = filled_shares * price - direction * filled
    base_off_plan = same_state_base_external_shares * price - direction * match(
        same_state_base_external_shares, tradable
    )
    delta = off_plan_signed - base_off_plan
    return OrderAudit(
        plan, tradable, after_cash, filled, off_plan_signed, delta, max(0.0, delta)
    )


def evaluate_tier_verdict(
    *,
    capital_cny: int,
    self_financing_ok: bool,
    continuous_accounting_ok: bool,
    phase_fill_rates: dict[int, tuple[float, float]],
    mean_cash_segments: tuple[float, float],
    min_comm_rates: tuple[float, float],
    paired_mean_vs_same_tier_bp: float,
    active_ir_all: float,
    ep48_same_tier_active_ir: float,
    paired_mean_vs_20m_bp: float,
    ci95_lower_vs_20m_bp: float,
    realized_betas: tuple[float, float],
    anchor_20m_betas: tuple[float, float] = (0.8530823396633708, 0.7892123735919893),
) -> str:
    """Evaluate independent pre-registered pass/fail gate for 2,000,000 or 5,000,000 CNY."""
    if capital_cny not in (2_000_000, 5_000_000):
        raise ValueError("Unsupported target tier")
    max_min_comm = 0.35 if capital_cny == 2_000_000 else 0.25
    flags = (self_financing_ok, continuous_accounting_ok)
    if not all(isinstance(flag, (bool, np.bool_)) for flag in flags):
        return "unevaluable_incomplete_metrics"
    if not all(flags):
        return "fail_accounting_or_self_financing"
    phases = set(range(5 if capital_cny == 2_000_000 else 2))
    if (
        not isinstance(phase_fill_rates, Mapping)
        or set(phase_fill_rates) != phases
        or any(not _integer(phase) for phase in phase_fill_rates)
    ):
        return "unevaluable_incomplete_metrics"
    ratios = (*phase_fill_rates.values(), mean_cash_segments, min_comm_rates)
    segments = (*ratios, realized_betas, anchor_20m_betas)
    if any(
        not isinstance(x, (list, tuple, np.ndarray)) or np.ndim(x) != 1 or len(x) != 2
        for x in segments
    ):
        return "unevaluable_incomplete_metrics"
    metrics = (
        paired_mean_vs_same_tier_bp,
        active_ir_all,
        ep48_same_tier_active_ir,
        paired_mean_vs_20m_bp,
        ci95_lower_vs_20m_bp,
        *(v for pair in segments for v in pair),
    )
    if not all(_finite(v) for v in metrics) or any(
        not 0 <= v <= 1 for pair in ratios for v in pair
    ):
        return "unevaluable_incomplete_metrics"
    if any(min(pair) < 0.90 for pair in phase_fill_rates.values()):
        return "fail_fill_rate_gate"
    if max(mean_cash_segments) > 0.10 or max(min_comm_rates) >= max_min_comm:
        return "fail_cash_or_commission_friction_gate"
    if paired_mean_vs_same_tier_bp < 0.0 or not (
        active_ir_all > ep48_same_tier_active_ir
    ):
        return "fail_same_tier_improvement_gate"
    beta_dev = max(abs(a - b) for a, b in zip(realized_betas, anchor_20m_betas))
    if (
        paired_mean_vs_20m_bp < -10.0
        or ci95_lower_vs_20m_bp <= -30.0
        or beta_dev > 0.10
    ):
        return "fail_20m_fidelity_gate"
    return "pass_engineering_viable"

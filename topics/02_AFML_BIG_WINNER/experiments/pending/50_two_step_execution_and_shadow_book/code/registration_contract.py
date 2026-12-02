"""Reference deterministic operators for the EP50 pre-execution registration contract.

Covers:
1. Schedule concentration & seat-proportional H5 keep_bound (scaled vs legacy 15%).
2. Exact SSE/SZSE continuous-auction price cages and daily closing-auction buy limits.
3. Two-step strict self-financing execution:
   - Step 1: expiring sells at down-limit protection, crediting confirmed net proceeds.
   - Step 2: positive underweight buys funded strictly by confirmed cash (L1-I intraday & L1-D daily).
4. Orthogonal single-auction limit-split operators (M1.1: sell-limit vs buy-limit relaxation).
5. EP48-compatible fill-rate audit, 5-gate tier verdict (with explicit F0.2 intraday source gate),
   and P2 20,000,000 CNY 3-book continuous prospective shadow trio validation.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from hashlib import sha256
from math import ceil, floor, isfinite
from numbers import Integral, Real
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo
import numpy as np


def _integer(value) -> bool:
    return isinstance(value, Integral) and not isinstance(value, bool)


def _finite(value) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def _cash_snapshot(amounts: Sequence[int]) -> tuple[int, ...]:
    if not len(amounts) or any(not _integer(v) or v < 0 for v in amounts):
        raise ValueError("Expected nonnegative integer cents per sleeve")
    return tuple(int(v) for v in amounts)


def _round_half_up_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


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


def ridge_keep_bound(universe_n: int, seats_k: int) -> int:
    """Standard 1.35x seat retention bound for Ridge sleeves."""
    if universe_n <= 0 or seats_k <= 0:
        raise ValueError("universe_n and seats_k must be positive")
    return min(universe_n, (135 * seats_k + 99) // 100)


def h5_keep_bound(universe_n: int, seats_k: int, *, mode: str = "scaled") -> int:
    """Retention bound for Liq-H5 sleeves.

    - 'scaled': ceil(0.015 * K * N), matching EP48's 4.5x buffer multiple at K=10 (45 at N=300)
      while tightening proportionally when K<10 (e.g. 27 at K=6, 23 at K=5).
    - 'legacy_15pct': EP49's unscaled ceil(0.15 * N) comparator (45 at N=300 even when K=6).
    """
    if universe_n <= 0 or seats_k <= 0:
        raise ValueError("universe_n and seats_k must be positive")
    if mode == "scaled":
        return min(universe_n, max(seats_k, (15 * seats_k * universe_n + 999) // 1000))
    if mode == "legacy_15pct":
        return min(universe_n, max(seats_k, (15 * universe_n + 99) // 100))
    raise ValueError(f"Unsupported h5 keep_bound mode: {mode}")


def board_kind(instrument_code: str) -> str:
    digits = instrument_code.partition(".")[0][-6:]
    if digits.startswith(("688", "689")):
        return "star"
    if digits.startswith(("300", "301")):
        return "chinext"
    return "main"


def min_legal_lot_shares(star: bool) -> int:
    return 200 if star else 100


def broker_fee_cents(
    value_cents: int, trade_date: str, *, buy: bool, commission_rate: float = 0.0003
) -> int:
    """Round each broker/statutory charge on the external net order to one cent."""
    if value_cents <= 0:
        return 0

    def charge(rate: str | float) -> int:
        return _round_half_up_int(Decimal(int(value_cents)) * Decimal(str(rate)))

    commission = max(500, charge(commission_rate))
    transfer = charge("0.00002" if trade_date < "2022-04-29" else "0.00001")
    stamp = 0 if buy else charge("0.001" if trade_date < "2023-08-28" else "0.0005")
    return commission + transfer + stamp


def default_buy_fee_cents(
    value_cents: int, trade_date: str, *, commission_rate: float = 0.0003
) -> int:
    return broker_fee_cents(
        value_cents, trade_date, buy=True, commission_rate=commission_rate
    )


def continuous_buy_cage_limit_cents(
    ref_price_cents: int,
    up_limit_cents: int,
    *,
    instrument_code: str,
    trade_date: str,
) -> int:
    """Dated SSE/SZSE continuous-auction (09:30-14:57) valid aggressive buy limit in cents."""
    if not (_integer(ref_price_cents) and _integer(up_limit_cents)):
        raise ValueError("Prices must be integer cents")
    if ref_price_cents <= 0 or up_limit_cents <= 0:
        raise ValueError("Prices must be positive")
    kind = board_kind(instrument_code)
    plus_2pct = _round_half_up_int(Decimal(int(ref_price_cents)) * Decimal("1.02"))
    if kind == "star" or (kind == "chinext" and trade_date < "2023-04-10"):
        return min(int(up_limit_cents), plus_2pct)
    if trade_date < "2023-04-10":
        return int(up_limit_cents)
    return min(int(up_limit_cents), max(int(ref_price_cents) + 10, plus_2pct))


def daily_close_buy_limit_cents(
    ref_open_cents: int, up_limit_cents: int, *, max_premium_bps: int = 500
) -> int:
    """Zero-lookahead daily-bar buy ceiling anchored strictly to already-known morning open."""
    if not (_integer(ref_open_cents) and _integer(up_limit_cents)):
        raise ValueError("Prices must be integer cents")
    if ref_open_cents <= 0 or up_limit_cents <= 0 or max_premium_bps < 0:
        raise ValueError("Invalid open, up_limit, or premium bps")
    scaled = _round_half_up_int(
        Decimal(int(ref_open_cents))
        * Decimal(10000 + int(max_premium_bps))
        / Decimal(10000)
    )
    return min(int(up_limit_cents), scaled)


def select_buffered_with_affordable_sub(
    ordered_candidates: Sequence[int],
    *,
    held_in_sleeve: set[int],
    seats_k: int,
    keep_bound: int,
    eligible_mask: Mapping[int, bool],
    close_price_cents: Mapping[int, int],
    star_mask: Mapping[int, bool],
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


def _allocate(quantity: int, weights: Sequence[float | int]) -> list[int]:
    """EP47/EP49 largest-remainder integer share/cent allocator, tie-breaking ascending sleeve index."""
    if not quantity:
        return [0] * len(weights)
    total = sum(weights)
    if total <= 0:
        return [0] * len(weights)
    if all(_integer(w) for w in weights):
        parts = [divmod(int(quantity) * int(w), int(total)) for w in weights]
        shares = [q for q, _ in parts]
        priority = sorted(range(len(parts)), key=lambda i: (-parts[i][1], i))
        for i in priority[: quantity - sum(shares)]:
            shares[i] += 1
        return shares
    parts = [quantity * w / total for w in weights]
    shares = [floor(x) for x in parts]
    priority = sorted(range(len(parts)), key=lambda i: (shares[i] - parts[i], i))
    for i in priority[: quantity - sum(shares)]:
        shares[i] += 1
    return shares


def _legal_buy_shares(raw_shares: int, star: bool) -> int:
    if raw_shares <= 0:
        return 0
    if star:
        return int(raw_shares) if raw_shares >= 200 else 0
    return (int(raw_shares) // 100) * 100


def _legal_sell_shares(raw_shares: int, total_account_inventory: int, star: bool) -> int:
    if raw_shares <= 0:
        return 0
    capped = min(int(raw_shares), int(total_account_inventory))
    if capped == int(total_account_inventory):
        return capped  # Full broker-account clearance permits odd-lot liquidation.
    return _legal_buy_shares(capped, star)


# Milliseconds since 09:30 Shanghai time. The historical one-second cancellation
# latency is a registered modelling assumption, not a broker acknowledgement.
BUY_ARRIVAL_MS = 1_000
EARLY_END_MS = 300_000


def _participation(rate: float) -> Fraction:
    if not _finite(rate) or not 0 < rate <= 1:
        raise ValueError("Participation rate must lie in (0, 1]")
    return Fraction(str(rate))


def _volume(volumes, j):
    value = volumes.get(j)
    if not _integer(value) or value < 0:
        raise ValueError(f"Missing or invalid market volume for security {j}")
    return int(value)


def early_prints(records):
    """Read trade-level (milliseconds, cents, shares) in exchange sequence."""
    if not isinstance(records, (list, tuple, np.ndarray)):
        raise ValueError("An explicit trade list is required, including on zero-volume days")
    previous = -1
    for row in records:
        if not isinstance(row, Mapping) or not {"ms", "price_cents", "shares"} <= row.keys():
            raise ValueError("Each early trade requires milliseconds, price and shares")
        ms, px, qty = (row[k] for k in ("ms", "price_cents", "shares"))
        if not all(_integer(v) for v in (ms, px, qty)) or not (
            previous <= ms < EARLY_END_MS and ms >= 0 and px > 0 and qty > 0
        ):
            raise ValueError("Invalid or out-of-sequence early trade")
        previous = ms
        yield int(ms), int(px), int(qty)


def _match_early(records, quantity, limit, rate, *, buy):
    """Consume integer participation capacity on eligible prints in time order."""
    eligible_volume = filled = value = 0
    if records is None:
        raise ValueError("Missing security in early trade tape")
    for ms, px, shares in early_prints(records):
        if buy:
            if ms <= BUY_ARRIVAL_MS or px > limit:
                continue
        elif ms > BUY_ARRIVAL_MS or px < limit:
            continue
        eligible_volume += shares
        capacity = eligible_volume * rate.numerator // rate.denominator
        take = min(quantity - filled, capacity - filled)
        value += take * px
        filled += take
        if filled == quantity:
            break
    return filled, value


@dataclass(frozen=True)
class Step1SellResult:
    sold_by_sleeve: dict[tuple[int, int], int]
    external_sold_shares: dict[int, int]
    fees_cents: dict[int, int]
    post_sell_holdings: dict[tuple[int, int], int]
    confirmed_cash_cents: tuple[int, ...]
    unsold_obligations: dict[tuple[int, int], int]
    call_sold_shares: dict[int, int]
    carry_sold_shares: dict[int, int]
    cancelled_shares: dict[int, int]
    call_cash_cents: tuple[int, ...]
    planned_sell_shares: dict[int, int]


def settle_step1_expiring_sells(
    *,
    opening_cash_cents: Sequence[int],
    opening_holdings: Mapping[tuple[int, int], int],
    sell_obligations: Mapping[tuple[int, int], int],
    sell_limit_cents: Mapping[int, int],
    exec_price_cents: Mapping[int, int],
    can_sell: Mapping[int, bool],
    star_mask: Mapping[int, bool],
    trade_date: str,
    commission_rate: float = 0.0003,
    market_volume_shares: Mapping[int, int] | None = None,
    early_trades: Mapping[int, Sequence[Mapping]] | None = None,
    max_participation_rate: float = 0.10,
) -> Step1SellResult:
    """Execute Step-1 expiring sell orders and credit 100% confirmed net proceeds to sleeve cash."""
    cash = list(_cash_snapshot(opening_cash_cents))
    n = len(cash)
    for balances in (opening_holdings, sell_obligations):
        if any(not _integer(p) or not 0 <= p < n or not _integer(q) or q < 0
               for (p, _), q in balances.items()):
            raise ValueError("Invalid sleeve, opening inventory or sell obligation")
    rate = _participation(max_participation_rate)
    if market_volume_shares is None and early_trades is not None:
        raise ValueError("Intraday matching requires explicit call volumes")

    holdings = {(p, j): int(q) for (p, j), q in opening_holdings.items() if q > 0}
    securities = sorted({j for (_, j), qty in sell_obligations.items() if qty > 0})
    sold_by_sleeve: dict[tuple[int, int], int] = {}
    external_sold: dict[int, int] = {}
    fees: dict[int, int] = {}
    unsold: dict[tuple[int, int], int] = {}
    call_sold, carry_sold, cancelled, planned = {}, {}, {}, {}
    call_cash = cash.copy()
    fee_cash_available = cash.copy()

    for j in securities:
        px = exec_price_cents.get(j)
        lim = sell_limit_cents.get(j)
        if not _integer(lim) or lim <= 0:
            raise ValueError(f"Invalid Step-1 limit for security {j}")
        inv = [holdings.get((p, j), 0) for p in range(n)]
        wants = [int(sell_obligations.get((p, j), 0)) for p in range(n)]
        if any(w > h for w, h in zip(wants, inv)):
            raise ValueError("Sell obligations exceed available holdings")
        total_want = sum(wants)
        if total_want <= 0:
            continue

        planned[j] = total_want
        submitted = _legal_sell_shares(total_want, sum(inv), bool(star_mask.get(j, False)))
        if not can_sell.get(j, False):
            submitted = 0
        vol = _volume(market_volume_shares, j) if market_volume_shares is not None else None
        if submitted and (vol is None or vol > 0) and not (_integer(px) and px > 0):
            raise ValueError(f"Unpriced Step-1 execution for security {j}")
        placed = _allocate(submitted, wants)
        # Protect a small odd-lot or a one-share partial sale against the minimum fee.
        smallest_fill = 1 if vol is not None else submitted
        minimum_value = smallest_fill * lim
        minimum_fee = broker_fee_cents(minimum_value, trade_date, buy=False,
                                       commission_rate=commission_rate)
        if vol is None:
            minimum_fees = _allocate(minimum_fee, placed)
            buffers = [max(0, f - q * lim) for f, q in zip(minimum_fees, placed)]
        else:
            buffers = [max(0, minimum_fee - lim) if q else 0 for q in placed]
        if any(b > a for b, a in zip(buffers, fee_cash_available)):
            submitted, placed = 0, [0] * n
        else:
            fee_cash_available = [a - b for a, b in zip(fee_cash_available, buffers)]
        call_qty = 0
        if submitted and (vol is None or vol > 0) and px >= lim:
            call_qty = submitted if vol is None else min(submitted, int(vol * rate))
        call_px = int(px) if call_qty else 0
        at_call = _allocate(call_qty, placed)
        call_value = call_qty * call_px
        call_fee = broker_fee_cents(call_value, trade_date, buy=False, commission_rate=commission_rate)
        for p, f in enumerate(_allocate(call_fee, at_call)):
            call_cash[p] += at_call[p] * call_px - f

        live = submitted - call_qty
        carry_qty = carry_value = 0
        if live and vol is not None:
            if early_trades is None or j not in early_trades:
                raise ValueError("Live auction remainder requires a continuous trade tape")
            carry_qty, carry_value = _match_early(early_trades[j], live, lim, rate, buy=False)
        remaining = [q - sold for q, sold in zip(placed, at_call)]
        late = _allocate(carry_qty, remaining)
        gross = [q * call_px + v for q, v in zip(at_call, _allocate(carry_value, late))]
        sleeve_sold = [a + b for a, b in zip(at_call, late)]
        filled_qty = call_qty + carry_qty
        fee = broker_fee_cents(sum(gross), trade_date, buy=False, commission_rate=commission_rate)
        sleeve_fees = _allocate(fee, gross)
        call_sold[j], carry_sold[j], cancelled[j] = call_qty, carry_qty, live - carry_qty

        external_sold[j] = filled_qty
        fees[j] = fee
        for p in range(n):
            if sleeve_sold[p] > 0:
                sold_by_sleeve[p, j] = sleeve_sold[p]
                rem_inv = inv[p] - sleeve_sold[p]
                if rem_inv > 0:
                    holdings[p, j] = rem_inv
                else:
                    holdings.pop((p, j), None)
                cash[p] += gross[p] - sleeve_fees[p]
            rem_ob = wants[p] - sleeve_sold[p]
            if rem_ob > 0:
                unsold[p, j] = rem_ob

    if min(call_cash) < 0 or min(cash) < 0:
        raise ArithmeticError("Broken sell-side fee reservation")
    return Step1SellResult(
        sold_by_sleeve=sold_by_sleeve,
        external_sold_shares=external_sold,
        fees_cents=fees,
        post_sell_holdings=holdings,
        confirmed_cash_cents=tuple(cash),
        unsold_obligations=unsold,
        call_sold_shares=call_sold, carry_sold_shares=carry_sold, cancelled_shares=cancelled,
        call_cash_cents=tuple(call_cash), planned_sell_shares=planned,
    )


@dataclass(frozen=True)
class Step2SeatTarget:
    sleeve: int
    security: int
    ideal_cents: int
    cap_cents: int | None = None


@dataclass(frozen=True)
class Step2BuyOrder:
    security: int
    buy_limit_cents: int
    external_by_sleeve: tuple[int, ...]


@dataclass(frozen=True)
class Step2FrozenBuys:
    trade_date: str
    commission_rate: float
    orders: tuple[Step2BuyOrder, ...]
    reserved_cents: tuple[int, ...]
    planned_buy_shares: dict[int, Fraction]
    plan_ref_cents: dict[int, int]


@dataclass(frozen=True)
class Step2BuyResult:
    bought_by_sleeve: dict[tuple[int, int], int]
    external_bought_shares: dict[int, int]
    fees_cents: dict[int, int]
    ending_holdings: dict[tuple[int, int], int]
    ending_cash_cents: tuple[int, ...]
    bought_value_cents: dict[int, int]


def _buy_order_reserve(
    external_by_sleeve: Sequence[int],
    limit_cents: int,
    trade_date: str,
    commission_rate: float,
) -> list[int]:
    total_qty = sum(external_by_sleeve)
    if total_qty <= 0:
        return [0] * len(external_by_sleeve)
    fee = broker_fee_cents(
        total_qty * limit_cents, trade_date, buy=True, commission_rate=commission_rate
    )
    # A partial fill can assign the entire minimum fee to a single sleeve. The
    # full-order fee at the limit bounds every possible charge to that sleeve.
    return [q * limit_cents + fee if q else 0 for q in external_by_sleeve]


def close_buy_budget(opening_cash_cents, confirmed_cash_cents, *, reuse_sale_proceeds):
    """The paired close arms share inventory and pricing; only this budget changes."""
    opening = _cash_snapshot(opening_cash_cents)
    confirmed = _cash_snapshot(confirmed_cash_cents)
    if len(opening) != len(confirmed):
        raise ValueError("Incompatible sleeve cash snapshots")
    if reuse_sale_proceeds:
        return confirmed
    return tuple(min(old, now) for old, now in zip(opening, confirmed))


def freeze_step2_confirmed_cash_buys(
    *,
    confirmed_cash_cents: Sequence[int],
    post_sell_holdings: Mapping[tuple[int, int], int],
    seats: Sequence[Step2SeatTarget],
    sizing_ref_price_cents: Mapping[int, int],
    buy_limit_cents: Mapping[int, int],
    star_mask: Mapping[int, bool],
    instrument_code: Mapping[int, str],
    trade_date: str,
    commission_rate: float = 0.0003,
) -> Step2FrozenBuys:
    """Size and pre-fund Step-2 buy orders strictly from Step-1 confirmed_cash_cents."""
    cash = _cash_snapshot(confirmed_cash_cents)
    n = len(cash)
    want: dict[tuple[int, int], float] = {}
    planned = {}
    references = {}
    seen = set()
    for s in seats:
        if not (_integer(s.sleeve) and 0 <= s.sleeve < n and _integer(s.ideal_cents) and s.ideal_cents >= 0):
            raise ValueError("Invalid Step2SeatTarget")
        if s.cap_cents is not None and not (_integer(s.cap_cents) and s.cap_cents >= 0):
            raise ValueError("Invalid seat cap")
        ref_px = sizing_ref_price_cents.get(s.security)
        lim_px = buy_limit_cents.get(s.security)
        if not (_integer(ref_px) and ref_px > 0 and _integer(lim_px) and lim_px > 0):
            raise ValueError(f"Missing positive ref/limit price for security {s.security}")
        key = (s.sleeve, s.security)
        if key in seen:
            raise ValueError("Duplicate Step-2 seat")
        seen.add(key)
        held = int(post_sell_holdings.get(key, 0))
        target_cents = (
            min(int(s.ideal_cents), int(s.cap_cents))
            if s.cap_cents is not None
            else int(s.ideal_cents)
        )
        ideal_shares = max(Fraction(0), Fraction(target_cents, int(ref_px)) - held)
        if ideal_shares:
            planned[s.security] = planned.get(s.security, 0) + ideal_shares
            references[s.security] = int(ref_px)
        pos_demand = float(ideal_shares)
        if s.cap_cents is not None:
            max_by_limit = max(0, int(s.cap_cents) // int(lim_px) - held)
            pos_demand = min(pos_demand, float(max_by_limit))
        if pos_demand > 0:
            want[s.sleeve, s.security] = pos_demand

    securities = sorted({j for _, j in want}, key=instrument_code.__getitem__)

    def build_order(j: int) -> Step2BuyOrder:
        weights = [max(0.0, want.get((p, j), 0.0)) for p in range(n)]
        qty = _legal_buy_shares(
            floor(sum(weights) + 1e-9), bool(star_mask.get(j, False))
        )
        return Step2BuyOrder(
            j, int(buy_limit_cents[j]), tuple(_allocate(qty, weights))
        )

    orders = {j: build_order(j) for j in securities}

    def total_reserves() -> list[int]:
        res = [0] * n
        for o in orders.values():
            for p, c_req in enumerate(
                _buy_order_reserve(
                    o.external_by_sleeve,
                    o.buy_limit_cents,
                    trade_date,
                    commission_rate,
                )
            ):
                res[p] += c_req
        return res

    reserved = total_reserves()
    while any(req > avail for req, avail in zip(reserved, cash)):
        p = next(i for i in range(n) if reserved[i] > cash[i])
        j = next(
            j
            for j in securities
            if _buy_order_reserve(
                orders[j].external_by_sleeve,
                orders[j].buy_limit_cents,
                trade_date,
                commission_rate,
            )[p]
            > 0
        )
        cut = max(1, ceil((reserved[p] - cash[p]) / orders[j].buy_limit_cents))
        want[p, j] = max(0.0, want.get((p, j), 0.0) - cut)
        orders[j] = build_order(j)
        reserved = total_reserves()

    return Step2FrozenBuys(
        trade_date=trade_date,
        commission_rate=commission_rate,
        orders=tuple(orders[j] for j in securities if sum(orders[j].external_by_sleeve) > 0),
        reserved_cents=tuple(reserved),
        planned_buy_shares=planned, plan_ref_cents=references,
    )


def settle_step2_buys(
    frozen: Step2FrozenBuys,
    *,
    confirmed_cash_cents: Sequence[int],
    post_sell_holdings: Mapping[tuple[int, int], int],
    exec_price_cents: Mapping[int, int] | None = None,
    can_buy: Mapping[int, bool],
    star_mask: Mapping[int, bool],
    early_trades: Mapping[int, Sequence[Mapping]] | None = None,
    market_volume_shares: Mapping[int, int] | None = None,
    max_participation_rate: float = 0.10,
) -> Step2BuyResult:
    """Settle Step-2 pre-funded buy orders against continuous-auction or closing/next-open prices."""
    cash = list(_cash_snapshot(confirmed_cash_cents))
    if len(cash) != len(frozen.reserved_cents) or any(
        c_avail < req for c_avail, req in zip(cash, frozen.reserved_cents)
    ):
        raise ValueError("Confirmed cash impaired relative to Step-2 frozen reservation")
    if market_volume_shares is not None:
        if early_trades is not None or any(_volume(market_volume_shares, o.security)
                                           for o in frozen.orders):
            raise ValueError("Positive-volume intraday buys require individual trades")
        early_trades = {o.security: () for o in frozen.orders}
        exec_price_cents = None
    if (early_trades is None) == (exec_price_cents is None):
        raise ValueError("Supply either an intraday trade tape or daily scenario prices")
    rate = _participation(max_participation_rate)

    holdings = {(p, j): int(q) for (p, j), q in post_sell_holdings.items() if q > 0}
    bought_by_sleeve: dict[tuple[int, int], int] = {}
    external_bought: dict[int, int] = {}
    fees: dict[int, int] = {}
    values: dict[int, int] = {}

    for o in frozen.orders:
        j = o.security
        planned_qty = sum(o.external_by_sleeve)
        filled_qty = value = 0
        if can_buy.get(j, False):
            if early_trades is not None:
                filled_qty, value = _match_early(
                    early_trades.get(j), planned_qty, o.buy_limit_cents, rate, buy=True
                )
            else:
                px = exec_price_cents.get(j)
                if not (_integer(px) and px > 0):
                    raise ValueError(f"Unpriced Step-2 execution for security {j}")
                if px <= o.buy_limit_cents:
                    filled_qty, value = planned_qty, planned_qty * int(px)

        sleeve_buys = (
            list(o.external_by_sleeve)
            if filled_qty == planned_qty
            else _allocate(filled_qty, o.external_by_sleeve)
        )
        fee = broker_fee_cents(
            value,
            frozen.trade_date,
            buy=True,
            commission_rate=frozen.commission_rate,
        )
        sleeve_fees = _allocate(fee, sleeve_buys)
        sleeve_values = _allocate(value, sleeve_buys)
        external_bought[j] = filled_qty
        values[j] = value
        fees[j] = fee
        for p, (q_buy, f_buy) in enumerate(zip(sleeve_buys, sleeve_fees)):
            if q_buy > 0:
                bought_by_sleeve[p, j] = q_buy
                holdings[p, j] = holdings.get((p, j), 0) + q_buy
                cash[p] -= sleeve_values[p] + f_buy

    if min(cash) < 0:
        raise ArithmeticError("Broken Step-2 self-financing reservation")
    return Step2BuyResult(
        bought_by_sleeve=bought_by_sleeve,
        external_bought_shares=external_bought,
        fees_cents=fees,
        ending_holdings=holdings,
        ending_cash_cents=tuple(cash),
        bought_value_cents=values,
    )


@dataclass(frozen=True)
class SplitLimitOrder:
    security: int
    buy_limit_cents: int
    sell_limit_cents: int
    closing_inventory: tuple[int, ...]
    crossed: tuple[int, ...]
    external: tuple[int, ...]


@dataclass(frozen=True)
class FrozenSplitOrders:
    signal_date: str
    trade_date: str
    commission_rate: float
    orders: tuple[SplitLimitOrder, ...]
    reserved_cents: tuple[int, ...]


@dataclass(frozen=True)
class BrokerFill:
    flows: dict[tuple[int, int], int]
    external_shares: dict[int, int]
    fees_cents: dict[int, int]
    cash_cents: tuple[int, ...]


def _split_broker_order(
    j: int,
    demand: Sequence[float],
    inventory: tuple[int, ...],
    buy_limit_cents: int,
    sell_limit_cents: int,
    star: bool,
) -> SplitLimitOrder:
    buys = [max(0.0, q) for q in demand]
    sells = [min(h, max(0.0, -q)) for q, h in zip(demand, inventory)]
    crossed = floor(min(sum(buys), sum(sells)) + 1e-9)
    crossed_buy = _allocate(crossed, buys)
    crossed_sell = _allocate(crossed, sells)
    net = sum(buys) - sum(sells)
    qty = floor(abs(net) + 1e-9)
    if net < 0 and qty == sum(inventory):
        pass
    elif star:
        qty = qty if qty >= 200 else 0
    else:
        qty = qty // 100 * 100
    direction = 1 if net >= 0 else -1
    same_side, already_crossed = (
        (buys, crossed_buy) if net >= 0 else (sells, crossed_sell)
    )
    residual = [max(0.0, q - x) for q, x in zip(same_side, already_crossed)]
    external = tuple(direction * x for x in _allocate(qty, residual))
    return SplitLimitOrder(
        j,
        buy_limit_cents,
        sell_limit_cents,
        inventory,
        tuple(x - y for x, y in zip(crossed_buy, crossed_sell)),
        external,
    )


def _split_order_reserve(
    order: SplitLimitOrder, trade_date: str, commission_rate: float
) -> list[int]:
    external_qty = abs(sum(order.external))
    net_buy = sum(order.external) > 0
    px_ref = order.buy_limit_cents if net_buy else order.sell_limit_cents
    value = external_qty * px_ref
    fee = broker_fee_cents(
        value, trade_date, buy=net_buy, commission_rate=commission_rate
    )
    reserve = []
    for internal, external in zip(order.crossed, order.external):
        max_fee = (
            (fee * abs(external) + external_qty - 1) // external_qty
            if external_qty
            else 0
        )
        internal_buy = max(0, internal) * order.buy_limit_cents
        ext_cash_need = (
            external * order.buy_limit_cents + max_fee
            if external > 0
            else external * order.sell_limit_cents + max_fee
        )
        reserve.append(internal_buy + max(0, ext_cash_need))
    return reserve


def freeze_split_limit_orders(
    *,
    base_demands: Mapping[tuple[int, int], float],
    close_holdings: Mapping[tuple[int, int], int],
    settled_cash_cents: Sequence[int],
    buy_limit_cents: Mapping[int, int],
    sell_limit_cents: Mapping[int, int],
    star_mask: Mapping[int, bool],
    instrument_code: Mapping[int, str],
    signal_date: str,
    trade_date: str,
    commission_rate: float = 0.0003,
) -> FrozenSplitOrders:
    """M1.1 single-auction order freezer with decoupled sell_limit_cents and buy_limit_cents."""
    cash = _cash_snapshot(settled_cash_cents)
    n = len(cash)
    if date.fromisoformat(signal_date) >= date.fromisoformat(trade_date):
        raise ValueError("Orders must be frozen before their trade date")
    want = dict(base_demands)
    securities = sorted({j for _, j in want}, key=instrument_code.__getitem__)
    for j in securities:
        b_lim = buy_limit_cents.get(j)
        s_lim = sell_limit_cents.get(j)
        if not (_integer(b_lim) and _integer(s_lim) and b_lim >= s_lim > 0):
            raise ValueError(f"Require buy_limit_cents >= sell_limit_cents > 0 for {j}")
    inventory = {
        j: tuple(int(close_holdings.get((p, j), 0)) for p in range(n))
        for j in securities
    }

    def order_for(j: int) -> SplitLimitOrder:
        return _split_broker_order(
            j,
            [want.get((p, j), 0.0) for p in range(n)],
            inventory[j],
            int(buy_limit_cents[j]),
            int(sell_limit_cents[j]),
            bool(star_mask.get(j, False)),
        )

    def reserves(ords: Mapping[int, SplitLimitOrder]) -> list[int]:
        res = [0] * n
        for o in ords.values():
            for p, c_req in enumerate(
                _split_order_reserve(o, trade_date, commission_rate)
            ):
                res[p] += c_req
        return res

    orders = {j: order_for(j) for j in securities}
    reserved = reserves(orders)
    while any(cost > limit for cost, limit in zip(reserved, cash)):
        p = next(i for i in range(n) if reserved[i] > cash[i])
        j = next(
            j
            for j in securities
            if _split_order_reserve(orders[j], trade_date, commission_rate)[p] > 0
        )
        key = (p, j)
        if want.get(key, 0.0) > 0:
            cut = max(1, ceil((reserved[p] - cash[p]) / int(buy_limit_cents[j])))
            want[key] = max(0.0, want[key] - cut)
        else:
            want[key] = 0.0
        orders[j] = order_for(j)
        reserved = reserves(orders)

    return FrozenSplitOrders(
        signal_date,
        trade_date,
        commission_rate,
        tuple(orders.values()),
        tuple(reserved),
    )


def settle_split_limit_open(
    frozen: FrozenSplitOrders,
    *,
    opening_cash_cents: Sequence[int],
    opening_holdings: Mapping[tuple[int, int], int],
    open_price_cents: Mapping[int, int],
    can_buy: Mapping[int, bool],
    can_sell: Mapping[int, bool],
    auction_date: str,
) -> BrokerFill:
    """Settle M1.1 single-auction orders with separate buy and sell limit checks."""
    if auction_date != frozen.trade_date:
        raise ValueError("Frozen order is only valid for its designated auction date")
    cash = list(_cash_snapshot(opening_cash_cents))
    if len(cash) != len(frozen.reserved_cents) or any(
        x < r for x, r in zip(cash, frozen.reserved_cents)
    ):
        raise ValueError("Frozen cash reservation impaired before the auction")
    flows: dict[tuple[int, int], int] = {}
    external: dict[int, int] = {}
    fees: dict[int, int] = {}
    for order in frozen.orders:
        j = order.security
        px = open_price_cents.get(j)
        if not (_integer(px) and px > 0):
            raise ValueError("Unpriced auction makes this account segment ineligible")
        px = int(px)
        if any(
            opening_holdings.get((p, j), 0) != q
            for p, q in enumerate(order.closing_inventory)
        ):
            external[j] = fees[j] = 0
            continue
        buy_ok = bool(can_buy.get(j, False)) and px <= order.buy_limit_cents
        sell_ok = bool(can_sell.get(j, False)) and px >= order.sell_limit_cents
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
        raise ArithmeticError("Broken split-limit cash reservation")
    return BrokerFill(flows, external, fees, tuple(cash))


@dataclass(frozen=True)
class OrderAudit:
    plan: float
    tradable: float
    after_cash: float
    filled: float
    off_plan_signed: float


@dataclass(frozen=True)
class ClockFill:
    session: int
    clock: str
    security: int
    planned_shares: Fraction
    filled_shares: int
    reference_cents: int


def two_step_fill_rows(session, sells, frozen_buys, buys, *, signal_close_cents):
    """One unsigned row per original security/order clock, including zero fills."""
    rows = []
    for clock, plan, fills, refs in (
        ("sell", sells.planned_sell_shares, sells.external_sold_shares, signal_close_cents),
        ("buy", frozen_buys.planned_buy_shares, buys.external_bought_shares, frozen_buys.plan_ref_cents),
    ):
        if set(fills) - plan.keys():
            raise ValueError("Fill with no original plan")
        for j, quantity in plan.items():
            rows.append(ClockFill(session, clock, j, Fraction(quantity), fills.get(j, 0), refs[j]))
    return rows


def two_step_fill_ratio(rows):
    """Sum matched reference notional / original reference notional for one segment and phase."""
    seen = set()
    planned = matched = Fraction(0)
    for r in rows:
        key = (r.session, r.clock, r.security)
        if key in seen or r.clock not in ("sell", "buy"):
            raise ValueError("Duplicate or invalid order clock")
        if not (r.planned_shares > 0 and _integer(r.filled_shares) and
                0 <= r.filled_shares <= r.planned_shares and
                _integer(r.reference_cents) and r.reference_cents > 0):
            raise ValueError("Invalid two-step plan, fill or reference price")
        seen.add(key)
        planned += r.planned_shares * r.reference_cents
        matched += r.filled_shares * r.reference_cents
    if planned == 0:
        raise ValueError("Empty two-step fill-rate denominator")
    return float(matched / planned)


def audit_net_order(
    plan_shares: float,
    tradable_shares: float,
    cash_shares: float,
    filled_shares: float,
    price: float,
) -> OrderAudit:
    """EP48/EP49-compatible order stage audit."""
    fields = (plan_shares, tradable_shares, cash_shares, filled_shares, price)
    if not all(x is not None and isfinite(x) for x in fields) or price <= 0:
        raise ValueError("Unpriced or missing order stage makes the segment ineligible")
    direction = np.sign(plan_shares)

    def match(shares: float, limit: float) -> float:
        return min(limit, max(0.0, direction * shares * price))

    plan = abs(plan_shares) * price
    tradable = match(tradable_shares, plan)
    after_cash = match(cash_shares, tradable)
    filled = match(filled_shares, tradable)
    off_plan_signed = filled_shares * price - direction * filled
    return OrderAudit(plan, tradable, after_cash, filled, off_plan_signed)


def evaluate_tier_verdict(
    *,
    capital_cny: int,
    intraday_source_ready: bool,
    baseline_replay_ok: bool | None = None,
    self_financing_ok: bool,
    continuous_accounting_ok: bool,
    phase_fill_rates: Mapping[int, tuple[float, float]],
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
    if not isinstance(intraday_source_ready, (bool, np.bool_)):
        return "unevaluable_incomplete_metrics"
    if not intraday_source_ready:
        return "blocked_missing_intraday_source"
    if not isinstance(baseline_replay_ok, (bool, np.bool_)):
        return "unevaluable_incomplete_metrics"
    if not baseline_replay_ok:
        return "fail_parent_reconciliation"
    if not all(isinstance(flag, (bool, np.bool_)) for flag in (self_financing_ok, continuous_accounting_ok)):
        return "unevaluable_incomplete_metrics"
    if not (self_financing_ok and continuous_accounting_ok):
        return "fail_accounting_or_self_financing"
    expected_phases = set(range(5 if capital_cny == 2_000_000 else 2))
    if (
        not isinstance(phase_fill_rates, Mapping)
        or set(phase_fill_rates) != expected_phases
        or any(not _integer(phase) for phase in phase_fill_rates)
    ):
        return "unevaluable_incomplete_metrics"
    max_min_comm = 0.35 if capital_cny == 2_000_000 else 0.25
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


@dataclass(frozen=True)
class CorridorTransferState:
    direction: str | None = None
    remaining_cents: int = 0
    ridge_earmarked_cents: tuple[int, ...] = (0,) * 10
    h5_earmarked_cents: tuple[int, ...] = (0,) * 5


def evaluate_corridor_close(
    state: CorridorTransferState,
    ridge_nav_cents: int,
    h5_nav_cents: int,
    *,
    lower_share: float = 0.65,
    upper_share: float = 0.75,
    target_share: float = 0.70,
) -> CorridorTransferState:
    """Evaluate 65%-75% corridor trigger at close, counting earmarks in recipient leg NAV once."""
    total = ridge_nav_cents + h5_nav_cents
    if total <= 0:
        raise ValueError("Total NAV must be positive")
    ridge_share = ridge_nav_cents / total
    if state.direction == "ridge_to_h5" and ridge_share <= target_share:
        state = replace(state, direction=None, remaining_cents=0)
    elif state.direction == "h5_to_ridge" and ridge_share >= target_share:
        state = replace(state, direction=None, remaining_cents=0)
    if state.direction is not None or (lower_share < ridge_share < upper_share):
        return state
    target_ridge = round(Fraction(str(target_share)) * total)
    deviation = ridge_nav_cents - target_ridge
    if deviation == 0:
        return state
    return replace(
        state,
        direction="ridge_to_h5" if deviation > 0 else "h5_to_ridge",
        remaining_cents=abs(deviation),
    )


@dataclass(frozen=True)
class ShadowBookSpec:
    book_id: str
    capital_cny: int
    h5_score_source: str  # "knn_60d_30n" | "quarter_static_top10"
    rebalance_mode: str  # "band_65_75_to_70" | "natural_drift"
    liquidity_gate: str  # "amihud20_exact_top_two_thirds"


def first_prospective_signal(sessions, accepted_at, receipts, *, accepted_manifest_sha256):
    """First common signal sealed after close and before the next session's first order."""
    zone = ZoneInfo("Asia/Shanghai")
    if accepted_at is None:
        return None
    import yaml

    root = Path(__file__).resolve().parents[1]
    manifest = root / "registration.sha256"
    if accepted_manifest_sha256 != sha256(manifest.read_bytes()).hexdigest():
        raise ValueError("Acceptance receipt does not identify the current registration")
    config = yaml.safe_load((root / "config.yaml").read_text())
    registered_on = date.fromisoformat(config["P2"]["governance_isolation"]["registration_date_floor"])
    if accepted_at.utcoffset() is None or accepted_at.astimezone(zone).date() < registered_on:
        raise ValueError("Invalid protocol acceptance timestamp")
    if any(a >= b for a, b in zip(sessions, sessions[1:])):
        raise ValueError("Trading sessions must be in increasing order")
    for day, next_day in zip(sessions, sessions[1:]):
        signal_close = datetime.combine(day, time(15), zone)
        if accepted_at >= signal_close or day not in receipts:
            continue
        sealed_at, hashes = receipts[day]
        next_submission = datetime.combine(next_day, time(9, 15), zone)
        if sealed_at.utcoffset() is None:
            raise ValueError("Signal receipt requires a timezone")
        if not signal_close <= sealed_at < next_submission:
            continue
        keys = {"ridge", "knn_h5", "static_h5", "universe_liquidity"}
        if keys == set(hashes) and all(
            isinstance(h, str) and len(h) == 64 and all(ch in "0123456789abcdef" for ch in h)
            for h in hashes.values()
        ):
            return day
    return None


def validate_shadow_trio(specs: Sequence[ShadowBookSpec]) -> bool:
    """Verify P2's 3-book orthogonal prospective shadow design at 20,000,000 CNY."""
    by_id = {s.book_id: s for s in specs}
    required = {"S20_knn_band", "S20_staticQ_band", "S20_knn_drift"}
    if len(specs) != 3 or set(by_id) != required:
        raise ValueError("Shadow trio must contain exactly S20_knn_band, S20_staticQ_band, S20_knn_drift")
    if any(
        s.capital_cny != 20_000_000
        or s.liquidity_gate != "amihud20_exact_top_two_thirds"
        for s in specs
    ):
        raise ValueError("All three shadow books must share 20M CNY capital and identical Amihud gate")
    knn_b, stat_b, knn_d = (
        by_id["S20_knn_band"],
        by_id["S20_staticQ_band"],
        by_id["S20_knn_drift"],
    )
    if not (
        knn_b.rebalance_mode == stat_b.rebalance_mode == "band_65_75_to_70"
        and knn_b.h5_score_source == "knn_60d_30n"
        and stat_b.h5_score_source == "quarter_static_top10"
    ):
        raise ValueError("knn_band vs staticQ_band must share identical corridor rebalancing")
    if not (
        knn_b.h5_score_source == knn_d.h5_score_source == "knn_60d_30n"
        and knn_d.rebalance_mode == "natural_drift"
    ):
        raise ValueError("knn_band vs knn_drift must share identical k-NN stock selection")
    return True

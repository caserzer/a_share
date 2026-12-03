"""Deterministic daily-bar order, attribution and decision contracts for EP50 follow-up V1."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from math import isfinite
from numbers import Integral, Real
from pathlib import Path
import numpy as np
import pandas as pd

CONTINUOUS_SPAN = ("2021-01-11", "2026-10-12")
CONTINUOUS_EXPECTED_SESSIONS = 1391
CONTINUOUS_ORDINARY_CLOSE_SESSIONS = 1390
CONTINUOUS_COMPLETE_MONTHS = 68
TARGET_CAPITAL_CNY = 5_000_000
ANCHOR_CAPITAL_CNY = 20_000_000
OUT_OF_SCOPE_CAPITAL_CNY = 2_000_000
PROXY_PAD_BPS = 100
STRICT_OPEN_PAD_BPS = 500
REBALANCE_MODES = ("drift", "band")
ALL_C5_PHASES = (0, 1)


@cache
def _v1():
    spec = spec_from_file_location(
        "ep50_v1_registration_contract",
        Path(__file__).with_name("registration_contract.py"),
    )
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _integer(value) -> bool:
    return isinstance(value, Integral) and not isinstance(value, bool)


def _finite(value) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def _round_half_up_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def can_trade_daily_close(
    *,
    session_tradable: bool,
    close_cents: int | None,
    up_limit_cents: int | None,
    down_limit_cents: int | None,
) -> tuple[bool, bool]:
    """Return (can_buy_close, can_sell_close) for a security at session e daily close.

    A security locked at statutory up-limit at the close cannot be bought (can_buy=False)
    but remains sellable (can_sell=True); symmetrically, a security locked at statutory
    down-limit at the close cannot be sold (can_sell=False) but remains buyable.
    """
    if not isinstance(session_tradable, (bool, np.bool_)):
        raise ValueError("session_tradable must be boolean")
    if not session_tradable:
        return False, False
    if not (
        _integer(close_cents)
        and _integer(up_limit_cents)
        and _integer(down_limit_cents)
    ):
        return False, False
    if not (int(close_cents) > 0 and int(up_limit_cents) > int(down_limit_cents) > 0):
        raise ValueError(
            "Tradable session requires close > 0 and up_limit > down_limit > 0"
        )
    px = int(close_cents)
    if not down_limit_cents <= px <= up_limit_cents:
        raise ValueError("Close price outside daily limits")
    return px < int(up_limit_cents), px > int(down_limit_cents)


def close_step2_sizing_and_limit(
    *,
    mode: str,
    open_cents: Mapping[int, int],
    close_cents: Mapping[int, int],
    up_limit_cents: Mapping[int, int],
    securities: Iterable[int],
    trade_date: str | None = None,
) -> tuple[dict[int, int], dict[int, int]]:
    """Compute Step-2 sizing reference prices and buy reservation limits in cents."""
    if mode == "C_2step_proxy":
        source, pad = close_cents, PROXY_PAD_BPS
    elif mode == "C_2step_strict":
        source, pad = open_cents, STRICT_OPEN_PAD_BPS
    else:
        raise ValueError(f"Unsupported close two-step mode: {mode}")
    refs, limits = {}, {}
    for j in securities:
        px = source.get(j)
        if not _integer(px) or px <= 0:
            raise ValueError(
                f"unevaluable_missing_plan_reference: {trade_date} buy security {j}"
            )
        refs[j] = int(px)
        upper = up_limit_cents.get(j)
        if pd.isna(upper):
            continue
        if not _integer(upper) or upper <= 0:
            raise ValueError(f"Invalid upper limit for security {j}")
        limits[j] = _v1().daily_close_buy_limit_cents(px, upper, max_premium_bps=pad)
    return refs, limits


@dataclass(frozen=True)
class SleeveRotationChoice:
    sleeve: int
    hold_sessions: int
    seats_k: int
    selected_securities: tuple[int, ...]


@dataclass(frozen=True)
class DailyCloseTwoStepResult:
    sell_result: object
    frozen_buys: object
    buy_result: object
    ending_holdings: dict[tuple[int, int], int]
    ending_cash_cents: tuple[int, ...]
    updated_due_sessions: dict[tuple[int, int], int]
    fill_audit_rows: list[object]


_CLOCK_ACTIONS = {
    "C_2step_proxy": ("sell_close", "freeze_proxy_close_buy", "buy_close"),
    "C_2step_strict": ("freeze_open_for_close_buy", "sell_close", "buy_close"),
    "D_close": ("sell_open", "freeze_open_for_close_buy", "buy_close"),
    "D_nextopen": (
        "settle_queued_open_buy",
        "sell_open",
        "freeze_nextopen_buy_at_close",
    ),
    "raw_close": ("pooled_close",),
    "raw_open": ("pooled_open",),
}


def eligible_clock_actions(clock: str, trade_date: str) -> tuple[str, ...]:
    """Identify permitted operations up to this session's registered valuation instant."""
    if (
        clock not in _CLOCK_ACTIONS
        or not CONTINUOUS_SPAN[0] <= trade_date <= CONTINUOUS_SPAN[1]
    ):
        raise ValueError("Unknown clock or date outside registered continuous span")
    actions = _CLOCK_ACTIONS[clock]
    if trade_date == CONTINUOUS_SPAN[1]:
        return tuple(
            a
            for a in actions
            if a in {"sell_open", "settle_queued_open_buy", "pooled_open"}
        )
    return actions


@dataclass(frozen=True)
class TerminalOpenSnapshot:
    ending_holdings: dict[tuple[int, int], int]
    ending_cash_cents: tuple[int, ...]
    updated_due_sessions: dict[tuple[int, int], int]
    outstanding_close_obligations: dict[tuple[int, int], int]
    pending_holdings: dict[tuple[int, int], int]
    claims_cents: tuple[int, ...]
    earmarked_cents: tuple[int, ...]
    nav_cents: int
    fill_audit_rows: tuple = ()


def _sleeve_equity(cash, claims, listed, pending, marks):
    equity = [int(c + r) for c, r in zip(cash, claims, strict=True)]
    for balances in (listed, pending):
        for (p, j), qty in balances.items():
            if qty:
                px = marks.get(j)
                if not _integer(px) or px <= 0:
                    raise ValueError(f"unevaluable_missing_valuation: security {j}")
                equity[p] += int(qty) * int(px)
    return equity


def _freeze_close_buys(
    mode,
    cash,
    claims,
    holdings,
    pending,
    rotations,
    open_prices,
    close_prices,
    upper,
    star,
    codes,
    date,
    rate,
    cap_multiple,
):
    marks = open_prices if mode == "C_2step_strict" else close_prices
    equity = _sleeve_equity(cash, claims, holdings, pending, marks)
    refs, limits = close_step2_sizing_and_limit(
        mode=mode,
        open_cents=open_prices,
        close_cents=close_prices,
        up_limit_cents=upper,
        securities={j for r in rotations for j in r.selected_securities},
        trade_date=date,
    )
    v1 = _v1()
    seats, unquotable = [], {}
    for r in rotations:
        ideal = _round_half_up_int(Decimal(equity[r.sleeve]) / int(r.seats_k))
        cap = _round_half_up_int(Decimal(str(cap_multiple)) * ideal)
        for j in r.selected_securities:
            if j in limits:
                seats.append(v1.Step2SeatTarget(r.sleeve, j, ideal, cap))
            else:
                demand = Fraction(min(ideal, cap), refs[j]) - holdings.get(
                    (r.sleeve, j), 0
                )
                if demand > 0:
                    unquotable[j] = unquotable.get(j, 0) + demand
    frozen = v1.freeze_step2_confirmed_cash_buys(
        confirmed_cash_cents=cash,
        post_sell_holdings=holdings,
        seats=seats,
        sizing_ref_price_cents=refs,
        buy_limit_cents=limits,
        star_mask=star,
        instrument_code=codes,
        trade_date=date,
        commission_rate=rate,
    )
    return replace(
        frozen,
        planned_buy_shares=frozen.planned_buy_shares | unquotable,
        plan_ref_cents=frozen.plan_ref_cents | {j: refs[j] for j in unquotable},
    )


def settle_daily_close_two_step(
    *,
    session_idx: int,
    mode: str,
    opening_cash_cents: Sequence[int],
    claims_cents: Sequence[int],
    opening_holdings: Mapping[tuple[int, int], int],
    pending_holdings: Mapping[tuple[int, int], int],
    due_sessions: Mapping[tuple[int, int], int],
    rotations: Sequence[SleeveRotationChoice],
    prev_close_cents: Mapping[int, int],
    open_cents: Mapping[int, int],
    close_cents: Mapping[int, int],
    up_limit_cents: Mapping[int, int],
    down_limit_cents: Mapping[int, int],
    session_tradable: Mapping[int, bool],
    star_mask: Mapping[int, bool],
    instrument_code: Mapping[int, str],
    trade_date: str,
    signal_sell_obligations: Mapping[tuple[int, int], int] | None = None,
    earmarked_cents: Sequence[int] | None = None,
    commission_rate: float = 0.0003,
    cap_multiple: float = 2.0,
) -> DailyCloseTwoStepResult | TerminalOpenSnapshot:
    """Opening cash is spendable after eligible releases. Earmarks are owned but locked.

    Supply the pre-sale listed and pending inventory after known overnight events, the
    frozen signal selections and the applicable due dates. A terminal call only marks
    custody at the open. Ordinary strict orders are frozen before reading close quotes.
    """
    if mode not in ("C_2step_proxy", "C_2step_strict"):
        raise ValueError(f"Unsupported mode: {mode}")
    n = len(opening_cash_cents)
    earmarks = (0,) * n if earmarked_cents is None else earmarked_cents
    if not n or any(
        len(bal) != n or any(not _integer(x) or x < 0 for x in bal)
        for bal in (opening_cash_cents, claims_cents, earmarks)
    ):
        raise ValueError("Invalid sleeve cash, claims or locked earmark")
    for inventory in (opening_holdings, pending_holdings):
        if any(
            not _integer(p) or not 0 <= p < n or not _integer(q) or q < 0
            for (p, _), q in inventory.items()
        ):
            raise ValueError("Invalid sleeve or inventory")
    if any(
        k not in due_sessions or not _integer(due_sessions[k])
        for k, q in opening_holdings.items()
        if q
    ):
        raise ValueError("Missing due session for listed holding")
    actions = eligible_clock_actions(mode, trade_date)
    obligations = {
        key: q
        for key, q in opening_holdings.items()
        if q and due_sessions[key] <= session_idx
    }
    if not actions:
        nav = sum(
            _sleeve_equity(
                opening_cash_cents,
                claims_cents,
                opening_holdings,
                pending_holdings,
                open_cents,
            )
        )
        return TerminalOpenSnapshot(
            ending_holdings=dict(opening_holdings),
            ending_cash_cents=tuple(opening_cash_cents),
            updated_due_sessions=dict(due_sessions),
            outstanding_close_obligations=obligations,
            pending_holdings=dict(pending_holdings),
            claims_cents=tuple(claims_cents),
            earmarked_cents=tuple(earmarks),
            nav_cents=nav + sum(earmarks),
        )

    if len({r.sleeve for r in rotations}) != len(rotations) or any(
        not 0 <= r.sleeve < n
        or r.seats_k <= 0
        or r.hold_sessions <= 0
        or len(set(r.selected_securities)) != len(r.selected_securities)
        or len(r.selected_securities) > r.seats_k
        for r in rotations
    ):
        raise ValueError("Invalid rotation or duplicate seat")
    selected = {
        (r.sleeve, j): session_idx + r.hold_sessions
        for r in rotations
        for j in r.selected_securities
    }
    if signal_sell_obligations is None:
        raise ValueError(
            "Ordinary turnover requires the sell obligations frozen at signal close"
        )
    if any(
        not _integer(p)
        or not 0 <= p < n
        or not _integer(q)
        or q <= 0
        or (p, j) in selected
        for (p, j), q in signal_sell_obligations.items()
    ):
        raise ValueError("Invalid frozen sell obligation")
    obligations = dict(signal_sell_obligations)
    for _, j in obligations:
        if not _integer(prev_close_cents.get(j)) or prev_close_cents[j] <= 0:
            raise ValueError(
                f"unevaluable_missing_plan_reference: {trade_date} sell security {j}"
            )

    # A rotating sleeve has already received its releasable earmark; the remaining
    # locked earmarks enter NAV but do not enter the trading equity or buy budget.
    def freeze(cash, inventory, close_marks):
        return _freeze_close_buys(
            mode,
            cash,
            claims_cents,
            inventory,
            pending_holdings,
            rotations,
            open_cents,
            close_marks,
            up_limit_cents,
            star_mask,
            instrument_code,
            trade_date,
            commission_rate,
            cap_multiple,
        )

    strict = mode == "C_2step_strict"
    frozen = freeze(opening_cash_cents, opening_holdings, {}) if strict else None
    reserved = frozen.reserved_cents if strict else (0,) * n
    sell_cash = tuple(c - r for c, r in zip(opening_cash_cents, reserved))
    relevant = {j for _, j in obligations} | {j for _, j in selected}
    permissions = {
        j: can_trade_daily_close(
            session_tradable=session_tradable.get(j, False),
            close_cents=close_cents.get(j),
            up_limit_cents=up_limit_cents.get(j),
            down_limit_cents=down_limit_cents.get(j),
        )
        for j in relevant
    }
    offers = {
        k: min(q, opening_holdings.get(k, 0))
        for k, q in obligations.items()
        if opening_holdings.get(k, 0) > 0
        and _integer(down_limit_cents.get(k[1]))
        and down_limit_cents[k[1]] > 0
    }
    v1 = _v1()
    sold = v1.settle_step1_expiring_sells(
        opening_cash_cents=sell_cash,
        opening_holdings=opening_holdings,
        sell_obligations=offers,
        sell_limit_cents=down_limit_cents,
        exec_price_cents=close_cents,
        can_sell={j: ok[1] for j, ok in permissions.items()},
        star_mask=star_mask,
        trade_date=trade_date,
        commission_rate=commission_rate,
    )
    planned = dict(sold.planned_sell_shares)
    unsold = dict(sold.unsold_obligations)
    for (p, j), q in obligations.items():
        unavailable = q - offers.get((p, j), 0)
        if unavailable:
            planned[j] = planned.get(j, 0) + unavailable
            unsold[p, j] = unsold.get((p, j), 0) + unavailable
    sold = replace(
        sold,
        planned_sell_shares=planned,
        unsold_obligations=unsold,
        confirmed_cash_cents=tuple(
            c + r for c, r in zip(sold.confirmed_cash_cents, reserved)
        ),
        call_cash_cents=tuple(c + r for c, r in zip(sold.call_cash_cents, reserved)),
    )
    if frozen is None:
        frozen = freeze(sold.confirmed_cash_cents, sold.post_sell_holdings, close_cents)
    bought = v1.settle_step2_buys(
        frozen,
        confirmed_cash_cents=sold.confirmed_cash_cents,
        post_sell_holdings=sold.post_sell_holdings,
        exec_price_cents=close_cents,
        can_buy={j: ok[0] for j, ok in permissions.items()},
        star_mask=star_mask,
    )
    due = {k: selected.get(k, due_sessions.get(k)) for k in bought.ending_holdings}
    rows = v1.two_step_fill_rows(
        session_idx, sold, frozen, bought, signal_close_cents=prev_close_cents
    )
    return DailyCloseTwoStepResult(
        sold,
        frozen,
        bought,
        bought.ending_holdings,
        bought.ending_cash_cents,
        due,
        rows,
    )


@dataclass(frozen=True)
class TimingLadderDecomposition:
    strict_minus_d_close_bp: np.ndarray
    proxy_minus_strict_bp: np.ndarray
    raw_close_minus_proxy_bp: np.ndarray
    raw_open_minus_raw_close_bp: np.ndarray
    total_raw_open_minus_d_close_bp: np.ndarray
    closure_error_bp: float


def decompose_timing_ladder_bp(
    *,
    raw_open_bp: pd.Series,
    raw_close_bp: pd.Series,
    c_2step_proxy_bp: pd.Series,
    c_2step_strict_bp: pd.Series,
    d_close_bp: pd.Series,
) -> TimingLadderDecomposition:
    """Telescope matched monthly clock contrasts. Inputs are net returns in basis points."""
    months = pd.period_range("2021-02", "2026-09", freq="M")
    inputs = (
        raw_open_bp,
        raw_close_bp,
        c_2step_proxy_bp,
        c_2step_strict_bp,
        d_close_bp,
    )
    if any(not isinstance(s, pd.Series) or not s.index.equals(months) for s in inputs):
        raise ValueError(
            "Expected the same ordered 68 calendar months (2021-02 through 2026-09)"
        )
    op, cl, proxy, strict, dc = (s.to_numpy(dtype=float) for s in inputs)
    if not all(np.isfinite(a).all() for a in (op, cl, proxy, strict, dc)):
        raise ValueError("Expected finite monthly returns")
    contrasts = (strict - dc, proxy - strict, cl - proxy, op - cl)
    total = op - dc
    err = float(np.max(np.abs(sum(contrasts) - total)))
    if err >= 1e-10:
        raise ArithmeticError(f"Monthly clock contrasts failed closure: {err}")
    return TimingLadderDecomposition(*contrasts, total, err)


def leg_contributions(start_nav, end_nav, net_inflow):
    """Return both legs' contributions to the account return over one common interval."""
    start, end, flows = (
        np.asarray(x, dtype=float) for x in (start_nav, end_nav, net_inflow)
    )
    if any(a.shape != (2,) or not np.isfinite(a).all() for a in (start, end, flows)):
        raise ValueError("Expected finite Ridge and H5 ledger values")
    if start.sum() <= 0 or abs(flows.sum()) >= 0.005:
        raise ValueError("Invalid account opening NAV or nonconserving transfer")
    return (end - start - flows) / start.sum()


def evaluate_continuous_5m_verdict(
    *,
    rebalance_mode: str,
    parent_5m_continuous_ok: bool,
    self_financing_ok: bool,
    strict_accounting_ok: bool,
    phase_fill_rates: Mapping[int, float],
    phase_mean_cash: Mapping[int, float],
    phase_min_comm_rates: Mapping[int, float],
    phase_active_irs: Mapping[int, float],
    phase_realized_betas: Mapping[int, float],
    paired_68m_mean_vs_5m_m2_liq_bp: float,
    same_mode_5m_m2_liq_active_ir: float,
    paired_68m_mean_vs_20m_bp: float,
    ci95_lower_68m_vs_20m_bp: float,
    same_mode_20m_realized_beta: float,
    primary_phase: int = 0,
) -> str:
    """Evaluate 1,391-session continuous 5,000,000 CNY verdict for C_2step_proxy."""
    if rebalance_mode not in REBALANCE_MODES:
        raise ValueError(f"Unsupported rebalance_mode: {rebalance_mode}")
    flags = (
        parent_5m_continuous_ok,
        self_financing_ok,
        strict_accounting_ok,
    )
    if not all(isinstance(f, (bool, np.bool_)) for f in flags):
        return "unevaluable_incomplete_metrics"
    if not parent_5m_continuous_ok:
        return "fail_parent_reconciliation"
    if not (self_financing_ok and strict_accounting_ok):
        return "fail_accounting_or_self_financing"

    expected_phases = set(ALL_C5_PHASES)
    phase_maps = (
        phase_fill_rates,
        phase_mean_cash,
        phase_min_comm_rates,
        phase_active_irs,
        phase_realized_betas,
    )
    if (
        not _integer(primary_phase)
        or primary_phase != 0
        or any(
            not isinstance(m, Mapping)
            or set(m) != expected_phases
            or any(not _integer(k) for k in m)
            for m in phase_maps
        )
    ):
        return "unevaluable_incomplete_metrics"

    scalars = (
        paired_68m_mean_vs_5m_m2_liq_bp,
        same_mode_5m_m2_liq_active_ir,
        paired_68m_mean_vs_20m_bp,
        ci95_lower_68m_vs_20m_bp,
        same_mode_20m_realized_beta,
        *(v for m in phase_maps for v in m.values()),
    )
    if not all(_finite(v) for v in scalars):
        return "unevaluable_incomplete_metrics"
    for bounded in (phase_fill_rates, phase_mean_cash, phase_min_comm_rates):
        if any(not 0.0 <= float(v) <= 1.0 for v in bounded.values()):
            return "unevaluable_incomplete_metrics"

    if min(phase_fill_rates.values()) < 0.90:
        return "fail_fill_rate_gate"
    if (
        max(phase_mean_cash.values()) > 0.10
        or max(phase_min_comm_rates.values()) >= 0.25
    ):
        return "fail_cash_or_commission_friction_gate"
    if paired_68m_mean_vs_5m_m2_liq_bp < 0.0 or not (
        phase_active_irs[primary_phase] > same_mode_5m_m2_liq_active_ir
    ):
        return "fail_same_tier_improvement_gate"
    max_beta_dev = max(
        abs(Decimal(str(b)) - Decimal(str(same_mode_20m_realized_beta)))
        for b in phase_realized_betas.values()
    )
    if (
        paired_68m_mean_vs_20m_bp < -10.0
        or ci95_lower_68m_vs_20m_bp <= -30.0
        or max_beta_dev > Decimal("0.10")
    ):
        return "fail_20m_fidelity_gate"
    return "pass_daily_proxy_gates"

"""Reference operations for the EP48 pre-execution contract."""

from dataclasses import dataclass, replace
from math import isfinite

import numpy as np
import pandas as pd


def exact_liquid_mask(amihud20_raw: np.ndarray, min_valid: int = 30) -> np.ndarray:
    """Exact rational tertile predicate: 3 * rank_avg <= 2 * N_ami with N_ami >= 30."""
    finite = np.isfinite(amihud20_raw)
    n_ami = int(finite.sum())
    out = np.zeros(len(amihud20_raw), dtype=bool)
    if n_ami < min_valid:
        return out
    ranks = pd.Series(amihud20_raw[finite]).rank(method="average", ascending=True).to_numpy()
    out[finite] = (3.0 * ranks) <= (2.0 * n_ami)
    return out


def select_carveout(
    n: int,
    r_rank: dict[int, int],
    q_rank: dict[int, int],
    liq_ok: dict[int, bool],
    held_p: set[int],
    filter_illiq: bool = True,
) -> tuple[list[int], list[int]]:
    """Deterministic two-step single-book seat selector for B and B_unfilt."""
    k = n // 10
    if k <= 0:
        return [], []
    l_r = min(n, (135 * k + 99) // 100)
    l_h = min(n, max(10, (15 * n + 99) // 100))
    m_cap = min(k, (3 * k + 5) // 10)

    by_q = sorted(q_rank, key=lambda j: q_rank[j])
    by_r = sorted(r_rank, key=lambda j: r_rank[j])

    def alpha_ok(j: int) -> bool:
        return bool(liq_ok[j]) if filter_illiq else True

    alpha_keep = [
        j
        for j in by_q
        if j in held_p and alpha_ok(j) and (q_rank[j] <= 10 or (q_rank[j] <= l_h and r_rank[j] > l_r))
    ][:m_cap]
    alpha_keep_set = set(alpha_keep)
    alpha_new = [
        j
        for j in by_q
        if j not in held_p and j not in alpha_keep_set and alpha_ok(j) and q_rank[j] <= 10
    ][: m_cap - len(alpha_keep)]
    c_alpha = alpha_keep + alpha_new
    alpha_set = set(c_alpha)

    rem = k - len(c_alpha)
    ridge_keep = [j for j in by_r if j not in alpha_set and j in held_p and r_rank[j] <= l_r][:rem]
    ridge_keep_set = set(ridge_keep)
    ridge_new = [
        j for j in by_r if j not in alpha_set and j not in ridge_keep_set
    ][: rem - len(ridge_keep)]
    choice = c_alpha + ridge_keep + ridge_new
    return choice, c_alpha


@dataclass(frozen=True)
class Lot:
    """Confirmed shares in one sleeve/security, with a stable acquisition ID."""

    lot_id: int
    shares: int
    due: int


def new_lot(lot_id, shares, entry, *, is_alpha, stratum, ridge_rank, ridge_bound):
    if shares <= 0 or stratum not in {"liquid", "high", "missing", "thin"}:
        raise ValueError("Require a confirmed acquisition and an explicit liquidity stratum")
    early = is_alpha and stratum == "high" and ridge_rank > ridge_bound
    return Lot(lot_id, shares, entry + (5 if early else 10))


def settle_due(lots, session, sold):
    """Apply confirmed transfers/sales for one security; preserve unfilled lots."""
    if sold < 0 or sold > sum(lot.shares for lot in lots if lot.due <= session):
        raise ValueError("Confirmed disposal exceeds due inventory")
    remaining = []
    for lot in sorted(lots, key=lambda item: (item.due, item.lot_id)):
        filled = min(sold, lot.shares) if lot.due <= session else 0
        sold -= filled
        if filled < lot.shares:
            remaining.append(replace(lot, shares=lot.shares - filled))
    return remaining


@dataclass(frozen=True)
class RelayOrder:
    instrument: str
    session: int
    shares: int
    budget_cents: int
    due: int


def relay_order(target, cash_available_session, rotation, segment_end,
                proceeds_cents, close_cents, *, star, buy_fee_cents):
    """Size one prebound purchase from one confirmed, unspent sale receipt."""
    session = cash_available_session + 1
    if not target or session >= min(rotation, segment_end) or close_cents is None or not isfinite(close_cents):
        return None
    if proceeds_cents < 0 or close_cents <= 0:
        raise ValueError("Invalid cash receipt or closing mark")
    minimum, step = (200, 1) if star else (100, 100)
    low, high = 0, proceeds_cents // (step * close_cents)
    while low < high:
        mid = (low + high + 1) // 2
        value = mid * step * close_cents
        if value + buy_fee_cents(value, session) <= proceeds_cents:
            low = mid
        else:
            high = mid - 1
    shares = low * step
    if shares < minimum:
        return None
    return RelayOrder(target, session, shares, proceeds_cents, rotation)


@dataclass(frozen=True)
class OrderAudit:
    plan: float
    tradable: float
    after_cash: float
    filled: float
    off_plan_signed: float


def audit_net_order(plan_shares, tradable_shares, cash_shares, filled_shares, price):
    """Stage inputs are signed broker nets for one security at one open."""
    fields = (plan_shares, tradable_shares, cash_shares, filled_shares, price)
    if not all(x is not None and isfinite(x) for x in fields) or price <= 0:
        raise ValueError("Unpriced or missing order stage makes the segment ineligible")
    direction = np.sign(plan_shares)

    def match(shares, limit):
        return min(limit, max(0.0, direction * shares * price))

    plan = abs(plan_shares) * price
    tradable = match(tradable_shares, plan)
    after_cash = match(cash_shares, tradable)
    filled = match(filled_shares, tradable)
    return OrderAudit(plan, tradable, after_cash, filled, filled_shares * price - direction * filled)


def segment_fill_rates(rows):
    plan = tradable = filled = 0.0
    for row in rows:
        plan += row.plan
        tradable += row.tradable
        filled += row.filled
    return (filled / plan if plan else None, filled / tradable if tradable else None)


def capacity_5m(b, m2, threshold=0.90):
    """Inputs are the full-plan fill rates for the two independently funded segments."""
    if len(b) != 2 or len(m2) != 2:
        raise ValueError("Expected two segment fill rates per account")
    if any(rate is None or not isfinite(rate) for rate in (*b, *m2)):
        return "unevaluable"
    if min(b) >= threshold and min(m2) >= threshold:
        return "both_pass"
    if min(b) >= threshold and all(x > y for x, y in zip(b, m2)):
        return "b_clears_m2_bottleneck"
    return "criterion_not_met"

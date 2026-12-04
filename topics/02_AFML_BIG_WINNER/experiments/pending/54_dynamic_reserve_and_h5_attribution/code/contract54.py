"""EP54 cash claims and previous-close risk signals. All cash arguments are cents."""

from dataclasses import replace
from importlib import import_module
from math import isfinite, sqrt
from numbers import Integral
from pathlib import Path
from statistics import stdev
import sys

PENDING = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PENDING))
ep53 = import_module("53_spot_defense_and_cash_allocation.code.contract53")
LEGS = ep53.LEGS
POLICIES = {"whole", "split", "delayed", "capped"}


def equity_target(returns_through_previous_close, signal):
    """lag10 ends ten exchange sessions before the ordinary signal cutoff."""
    if signal not in ("sym20", "semi20", "lag10"):
        raise ValueError("Unknown equity signal")
    end = len(returns_through_previous_close) - (10 if signal == "lag10" else 0)
    if end < 20:
        return 1.0
    window = tuple(returns_through_previous_close[end - 20:end])
    if not all(r is not None and isfinite(r) for r in window):
        return 1.0
    if signal == "semi20":
        risk = sqrt(252 * sum(min(r, 0.0) ** 2 for r in window) / 20)
        target = 0.13 / sqrt(2)
    else:
        risk = sqrt(252) * stdev(window)
        target = 0.13
    return min(1.0, target / risk) if risk > 0 else 1.0


def _whole_cents(values):
    return all(isinstance(n, Integral) and not isinstance(n, bool) and n >= 0 for n in values)


def reserve_day(state, session, request, active, opening, seats, policies, *, prior_equity=None):
    """Settle one ordinary refund/funding day on the EP53 cash-reserve ledger.

    prior_equity carries prior sleeve-owned claims and excludes leg-only claims.
    Active legs have one scheduled sleeve apiece. A cap is shared by all FIFO
    claims paid to that sleeve on the day. The caller supplies no terminal day.
    """
    if set(policies) != set(LEGS) or any(p not in POLICIES for p in policies.values()):
        raise ValueError("Both legs need a registered receipt policy")
    if set(active) != set(opening) or set(active) - set(LEGS) or not _whole_cents(opening.values()):
        raise ValueError("Expected settled cash for each active leg")
    if set(seats) != set(LEGS) or any(len(weights) == 0 or not _whole_cents(weights) or min(weights) <= 0
                                       for weights in seats.values()):
        raise ValueError("Each sleeve needs a positive seat weight")
    if any(not isinstance(p, Integral) or not 0 <= p < len(seats[leg]) for leg, p in active.items()):
        raise ValueError("Invalid active sleeve")

    # With no active sleeves the frozen parent assigns leg ownership, carries old
    # claims, and makes no payment or deposit. Its leg debt and request id are exact.
    assigned_day = ep53.parking_open(state, session, request, {}, {}, seats, ep53.BY_LEG)
    assigned = []
    for claim in assigned_day.assigned:
        if policies[claim.leg] == "split":
            parts = ep53.allocate_cents(claim.cents, seats[claim.leg])
            assigned.extend(replace(claim, sleeve=i, cents=n) for i, n in enumerate(parts) if n)
        else:
            assigned.append(claim)
    queue = (*state.unpaid, *assigned)
    capacity = {}
    for leg, sleeve in active.items():
        if policies[leg] != "capped":
            continue
        marks = None if prior_equity is None else prior_equity.get(leg)
        if marks is None or len(marks) != len(seats[leg]) or not _whole_cents(marks):
            raise ValueError("Cap requires prior cent marks for all sleeves of the leg")
        unowned = sum(c.cents for c in queue if c.leg == leg and c.sleeve is None)
        total = sum(marks) + unowned
        target = 5 * total * seats[leg][sleeve] // (4 * sum(seats[leg]))
        capacity[leg] = max(0, target - marks[sleeve])

    available = dict(opening)
    paid, unpaid = [], []
    for claim in queue:
        leg = claim.leg
        sleeve = active.get(leg)
        delay = 3 if policies[leg] == "delayed" else 0
        if sleeve is None or claim.sleeve not in (None, sleeve) or session - claim.assigned_session < delay:
            unpaid.append(claim)
            continue
        amount = min(capacity.get(leg, claim.cents), claim.cents)
        if amount:
            paid.append(ep53.Payment(replace(claim, cents=amount), session, sleeve))
            available[leg] += amount
            if leg in capacity:
                capacity[leg] -= amount
        if amount < claim.cents:
            unpaid.append(replace(claim, cents=claim.cents - amount))

    weights = [available.get(leg, 0) for leg in LEGS]
    actual = min(max(0, request), sum(weights))
    parts = ep53.allocate_cents(actual, weights)
    deposited = {leg: value for leg, value in zip(LEGS, parts) if value}
    for leg, value in deposited.items():
        available[leg] -= value
    outstanding = tuple(old + add for old, add in zip(assigned_day.state.outstanding, parts, strict=True))
    next_state = replace(assigned_day.state, outstanding=outstanding, unpaid=tuple(unpaid))
    return ep53.ParkingDay(next_state, assigned_day.request_id, request, tuple(assigned),
                           tuple(paid), deposited, available)


def donor_capacity(equity, leg_equity, seats, total_seats, free_cash, *, prior_day_debits=0):
    """Largest whole-cent debit that leaves the donor at or above its seat-weighted mean."""
    if (not _whole_cents((equity, leg_equity, seats, total_seats, free_cash, prior_day_debits))
            or not 0 < seats <= total_seats or equity > leg_equity):
        raise ValueError("Invalid donor snapshot")
    excess = (equity * total_seats - leg_equity * seats) // total_seats
    return min(free_cash, max(0, excess - prior_day_debits))


def internal_tranche(equities, seats, donor, free_cash, leg_only_claims=0, *, prior_day_debits=0):
    """One expiring donor, one prior snapshot, new same-leg earmarks in cents."""
    if (len(equities) == 0 or len(equities) != len(seats) or not 0 <= donor < len(seats)
            or not _whole_cents((*equities, *seats, free_cash, leg_only_claims)) or min(seats) == 0):
        raise ValueError("Invalid same-leg snapshot")
    total = sum(equities) + leg_only_claims
    weight = sum(seats)
    room = donor_capacity(equities[donor], total, seats[donor], weight, free_cash,
                          prior_day_debits=prior_day_debits)
    if 2 * equities[donor] * weight <= 3 * total * seats[donor]:
        return tuple(0 for _ in seats)
    gaps = [
        (total * w - value * weight) // weight if 5 * value * weight < 3 * total * w else 0
        for value, w in zip(equities, seats, strict=True)
    ]
    return tuple(ep53.allocate_cents(min(room, sum(gaps)), gaps))


def internal_from_journals(equities, seats, donor, free_cash, leg_only_claims, *,
                           session, leg, ridge_sleeves, parking_deposits, stock_transfers):
    """Use actual prior outflows for this session and sleeve. Free cash is post-settlement."""
    if leg not in LEGS or ridge_sleeves not in (5, 10):
        raise ValueError("Unknown schedule or leg")
    slot = donor if leg == "ridge" else ridge_sleeves + donor
    debits = [n for day, _, owner, local, n in parking_deposits
              if (day, owner, local) == (session, leg, donor)]
    debits.extend(n for day, p, label, n in stock_transfers
                  if (day, p, label) == (session, slot, "withheld"))
    if not _whole_cents(debits):
        raise ValueError("Expected actual nonnegative outflows")
    return internal_tranche(equities, seats, donor, free_cash, leg_only_claims, prior_day_debits=sum(debits))

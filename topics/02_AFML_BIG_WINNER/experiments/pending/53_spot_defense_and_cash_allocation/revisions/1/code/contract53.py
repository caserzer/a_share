"""Integer-cent allocation rules frozen before EP53's account replays."""

from importlib import import_module
from numbers import Integral
from pathlib import Path
import sys

PENDING = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PENDING))
ep50 = import_module("50_two_step_execution_and_shadow_book.code.registration_contract")
allocate_cents = ep50._allocate


def initial_sleeves(config, arm, phase):
    """Return initial Ridge sleeve cents, H5 sleeve cents and ringfenced defense cents."""
    spec = config["static_arms"][arm]
    stock = config["stock"]
    defense = 100 * config["defense"][spec["defense"]]["initial_cny"]
    available = 100 * config["history"]["capital_cny"] - defense
    leg_weights = stock["leg_weights_pct"]
    ridge, h5 = allocate_cents(available, [leg_weights["ridge"], leg_weights["h5"]])
    ridge_seats = stock["schedule"][spec["schedule"]]["ridge_seats_by_phase"][phase]
    return allocate_cents(ridge, ridge_seats), allocate_cents(h5, [1] * stock["h5"]["sleeves"]), defense


def assign_return(amount_cents, outstanding, initial_sleeves_by_leg, rule):
    """Book ownership once. Keys (leg, None) are payable to the leg's next active sleeve."""
    if set(outstanding) != {"ridge", "h5"}:
        raise ValueError("Expected outstanding contributions for both legs")
    for n in (amount_cents, *outstanding.values()):
        if isinstance(n, bool) or not isinstance(n, Integral) or n < 0:
            raise ValueError("Refund and contributions must be nonnegative integer cents")
    if amount_cents > sum(outstanding.values()):
        raise ValueError("Refund exceeds unassigned reserve")
    if rule not in {"leg_claim_to_next_active_sleeve", "leg_claim_split_by_initial_sleeve_principal"}:
        raise ValueError(f"Unknown return rule: {rule}")

    legs = ("ridge", "h5")
    assigned = allocate_cents(amount_cents, [outstanding[leg] for leg in legs])
    remaining = outstanding.copy()
    claims = {}
    for leg, amount in zip(legs, assigned):
        remaining[leg] -= amount
        if not amount:
            continue
        if rule == "leg_claim_to_next_active_sleeve":
            claims[leg, None] = amount
        else:
            weights = initial_sleeves_by_leg[leg]
            if not len(weights) or any(not isinstance(w, Integral) or w <= 0 for w in weights):
                raise ValueError(f"Missing sleeve capital for {leg}")
            for sleeve, cents in enumerate(allocate_cents(amount, weights)):
                if cents:
                    claims[leg, sleeve] = cents
    return remaining, claims


def release_returns(claims, active_by_leg):
    """Settle eligible old and newly assigned claims, returning unpaid claims and payments."""
    unpaid, paid = {}, {}
    for (leg, sleeve), cents in claims.items():
        active = active_by_leg.get(leg)
        if active is None or (sleeve is not None and sleeve != active):
            unpaid[leg, sleeve] = cents
        else:
            key = leg, active
            paid[key] = paid.get(key, 0) + cents
    return unpaid, paid

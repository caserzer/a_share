"""Integer-cent account transitions frozen before EP53's candidate replays."""

from dataclasses import dataclass, replace
from importlib import import_module
from numbers import Integral
from pathlib import Path
import sys

PENDING = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PENDING))
ep50 = import_module("50_two_step_execution_and_shadow_book.code.registration_contract")
allocate_cents = ep50._allocate
LEGS = ("ridge", "h5")
BY_LEG = "leg_claim_to_next_active_sleeve"
BY_SLEEVE = "leg_claim_split_by_initial_sleeve_principal"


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


def weighted_corridor_tranche(state, free_cash_cents, ridge_weights, h5_weights):
    """Apply one natural expiry to the native CorridorTransferState, preserving prior earmarks."""
    if state.direction is None:
        return state, 0, ()
    recipients = {"h5_to_ridge": ("ridge_earmarked_cents", ridge_weights),
                  "ridge_to_h5": ("h5_earmarked_cents", h5_weights)}
    field, weights = recipients[state.direction]
    prior = getattr(state, field)
    if len(weights) != len(prior) or not len(weights) or any(not isinstance(w, Integral) or w <= 0 for w in weights):
        raise ValueError("Recipient weights do not match corridor sleeves")
    if not isinstance(free_cash_cents, Integral) or free_cash_cents < 0:
        raise ValueError("Expected nonnegative free cash in cents")
    amount = min(state.remaining_cents, free_cash_cents)
    tranche = tuple(allocate_cents(amount, weights))
    remaining = state.remaining_cents - amount
    updated = tuple(a + b for a, b in zip(prior, tranche, strict=True))
    state = replace(state, direction=state.direction if remaining else None,
                    remaining_cents=remaining, **{field: updated})
    return state, amount, tranche


@dataclass(frozen=True)
class ReturnClaim:
    request_id: str
    assigned_session: int
    leg: str
    sleeve: int | None  # None is a leg claim until its next rotation.
    cents: int


@dataclass(frozen=True)
class Payment:
    claim: ReturnClaim
    paid_session: int
    paid_sleeve: int

    @property
    def waiting_sessions(self):
        return self.paid_session - self.claim.assigned_session


@dataclass(frozen=True)
class ParkingState:
    book_id: str
    outstanding: tuple[int, int] = (0, 0)  # Ridge, H5, excluding every assigned return.
    unpaid: tuple[ReturnClaim, ...] = ()
    last_session: int = -1

    @property
    def unassigned(self):
        return sum(self.outstanding)

    def pending_at(self, cutoff_session):
        if cutoff_session < self.last_session:
            raise ValueError("Use the state at the observation cutoff")
        return tuple((claim, cutoff_session - claim.assigned_session) for claim in self.unpaid)


@dataclass(frozen=True)
class ParkingDay:
    state: ParkingState
    request_id: str
    request_cents: int
    assigned: tuple[ReturnClaim, ...]
    paid: tuple[Payment, ...]
    deposited: dict[str, int]
    available: dict[str, int]  # Settled cents by active leg, after payments and deposits.


def parking_open(state, session, request_cents, active, opening, principal, rule):
    """Assign negative requests, pay eligible claims, then fund positive requests before sales."""
    if session <= state.last_session or set(active) != set(opening) or set(active) - set(LEGS):
        raise ValueError("Expected one ordinary transition per session and cash for each active sleeve")
    if not isinstance(request_cents, Integral) or any(
        not isinstance(n, Integral) or n < 0 for n in (*state.outstanding, *opening.values())
    ):
        raise ValueError("Cash and outstanding contributions must be nonnegative integer cents")
    if rule not in (BY_LEG, BY_SLEEVE) or any(not 0 <= s < len(principal[leg]) for leg, s in active.items()):
        raise ValueError("Unknown return rule or invalid active sleeve")
    debt = list(state.outstanding)
    request_id = f"{state.book_id}/{session}"
    assigned = []
    refund = min(max(-request_cents, 0), state.unassigned)
    for idx, amount in enumerate(allocate_cents(refund, debt)):
        if not amount:
            continue
        leg = LEGS[idx]
        debt[idx] -= amount
        if rule == BY_LEG:
            assigned.append(ReturnClaim(request_id, session, leg, None, amount))
        else:
            weights = principal[leg]
            if not len(weights) or any(not isinstance(w, Integral) or w <= 0 for w in weights):
                raise ValueError(f"Missing initial sleeve weights for {leg}")
            for sleeve, cents in enumerate(allocate_cents(amount, weights)):
                if cents:
                    assigned.append(ReturnClaim(request_id, session, leg, sleeve, cents))

    available = dict(opening)
    unpaid, paid = [], []
    for claim in (*state.unpaid, *assigned):
        receiver = active.get(claim.leg)
        if receiver is None or (claim.sleeve is not None and claim.sleeve != receiver):
            unpaid.append(claim)
        else:
            available[claim.leg] += claim.cents
            paid.append(Payment(claim, session, receiver))

    weights = [available.get(leg, 0) for leg in LEGS]
    deposit = min(max(request_cents, 0), sum(weights))
    deposited = {}
    for idx, cents in enumerate(allocate_cents(deposit, weights)):
        if cents:
            leg = LEGS[idx]
            deposited[leg] = cents
            debt[idx] += cents
            available[leg] -= cents
    next_state = ParkingState(state.book_id, tuple(debt), tuple(unpaid), session)
    return ParkingDay(next_state, request_id, request_cents, tuple(assigned), tuple(paid), deposited, available)

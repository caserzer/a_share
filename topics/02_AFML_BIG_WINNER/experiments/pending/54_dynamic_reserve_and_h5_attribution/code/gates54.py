"""EP54 D3 and D4 gates. The decision units are scheduled rotations and P00 episodes."""

from bisect import bisect_left
from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from math import isfinite
from numbers import Integral

CELLS = tuple(product((0, 1), (1, 2), ("ridge", "h5")))


@dataclass(frozen=True)
class Rotation:
    session: int
    prior_index_return20: float
    sym: float
    semi: float
    basket_return: float


def downside_states(rotations):
    """One row per actual leg rotation on common support, with a mature basket."""
    counts = {regime: {"days": 0, **{name + suffix: 0 for name in ("sym", "semi") for suffix in
                                    ("", "_amount", "_positive", "_negative", "_zero", "_gain_sum", "_loss_sum")}}
              for regime in ("up", "down", "flat")}
    seen = set()
    for r in rotations:
        if r.session in seen:
            raise ValueError("Duplicate rotation in one phase, segment and leg")
        seen.add(r.session)
        if not (0 <= r.sym <= 1 and 0 <= r.semi <= 1 and
                isfinite(r.prior_index_return20) and isfinite(r.basket_return)):
            raise ValueError("Expected complete common rotation inputs")
        if r.sym == r.semi == 1:
            continue
        regime = "up" if r.prior_index_return20 > 0 else "down" if r.prior_index_return20 < 0 else "flat"
        bucket = counts[regime]
        bucket["days"] += 1
        for name, target in (("sym", r.sym), ("semi", r.semi)):
            if target < 1:
                bucket[name] += 1
                bucket[name + "_amount"] += 1 - target
                bucket[name + "_positive"] += int(r.basket_return > 0)
                bucket[name + "_negative"] += int(r.basket_return < 0)
                bucket[name + "_zero"] += int(r.basket_return == 0)
                bucket[name + "_gain_sum"] += max(r.basket_return, 0)
                bucket[name + "_loss_sum"] += min(r.basket_return, 0)
    return counts


def material_tightenings(targets):
    """Indices of episode starts on an unbroken session grid. None marks unavailable history.

    A five-day pre-window supplies the first evaluable condition; a previous
    evaluable false condition is required to identify a new episode.
    """
    values = [None if e is None else Decimal(str(e)) for e in targets]
    if any(v is not None and (not v.is_finite() or not 0 <= v <= 1) for v in values):
        raise ValueError("Target fraction outside [0, 1]")
    events = []
    previous = None
    for i in range(5, len(values)):
        window = values[i - 5:i + 1]
        if None in window:
            previous = None
            continue
        active = max(window[-2] - window[-1], window[0] - window[-1]) >= Decimal("0.10")
        if active and previous is False:
            events.append(i)
        previous = active
    return events


def align_events(events, rotations, complete_baskets, *, segment, horizon):
    """Map each event to its first scheduled rotation. Never skip a missing basket to find a winner."""
    start, end = segment
    if horizon not in (5, 10) or start > end or any(b <= a for a, b in zip(rotations, rotations[1:])):
        raise ValueError("Expected ordered unique scheduled rotations and a registered holding period")
    seen = set()
    audit = []
    for event in sorted(events):
        if not start <= event <= end:
            continue
        index = bisect_left(rotations, event)
        day = rotations[index] if index < len(rotations) else None
        if day is None or day + horizon > end:
            status = "outside_window"
        elif day not in complete_baskets:
            status = "missing_basket"
        elif day in seen:
            status = "same_rotation"
        else:
            status = "eligible"
            seen.add(day)
        audit.append((event, day, status))
    return audit


def signal_gate(name, rows, policy):
    """D3 summary input is keyed by (phase, segment, leg). D4 is independent."""
    if name not in ("timing", "downside", "asymmetric"):
        raise ValueError("Unknown D3 gate")
    if set(rows) != set(CELLS) or any(not rows[k]["inputs_complete"] for k in CELLS):
        return "BLOCKED_DATA"
    weights = policy["leg_weights"]
    minimum = policy["event_cell_min_distinct_tightenings_per_signal_leg"]
    gaps = {0: [], 1: []}
    passed = []
    for phase, segment in product((0, 1), (1, 2)):
        legs = {leg: rows[phase, segment, leg] for leg in weights}
        if name == "downside":
            states = {leg: downside_states(r["rotations"]) for leg, r in legs.items()}
            changes = []
            for regime in ("up", "down"):
                cells = {leg: states[leg][regime] for leg in weights}
                if any(c["days"] < policy["state_min_rotations_per_regime"] for c in cells.values()):
                    return "INSUFFICIENT_EVENTS"
                changes.append(sum(weights[k] * (c["semi"] - c["sym"]) / c["days"] for k, c in cells.items()))
            passed.append(changes[0] < 0 and changes[1] >= 0)
        elif name == "timing":
            if any(min(r["sym_material_events"], r["lag_material_events"]) < minimum for r in legs.values()):
                return "INSUFFICIENT_EVENTS"
            gap = sum(weights[k] * (r["sym_material_median_mdd"] - r["lag_material_median_mdd"])
                      for k, r in legs.items())
            if not isfinite(gap):
                return "BLOCKED_DATA"
            gaps[phase].append(gap)
        else:
            if any(r["sym_events"] < minimum for r in legs.values()):
                return "INSUFFICIENT_EVENTS"
            values = [legs[k]["sym_mean_return"] for k in ("ridge", "h5")]
            if not all(isfinite(v) for v in values):
                return "BLOCKED_DATA"
            passed.append(values[0] < 0 < values[1])
    if name == "timing":
        passed = [sum(v) / len(v) > 0 for v in gaps.values()]
    return "ELIGIBLE" if all(passed) else "GATE_NOT_MET"


@dataclass(frozen=True)
class FundingDay:
    session: int
    request: int
    deposited: int
    net_sold: tuple[int, ...]     # Settled sale proceeds for each active sleeve, cents
    free_cash: tuple[int, ...]    # Its available post-sale cash before fixing buys, cents
    index_return5: float | None  # None at the right-censored horizon


def sale_cash_evidence(days):
    """First qualifying day per positive request episode; exclude overlapping return windows."""
    selected = []
    episode_start = None
    last_session = None
    evaluable = set()
    qualified = set()
    for day in days:
        if last_session is not None and day.session != last_session + 1:
            raise ValueError("D4 needs consecutive ordinary sessions including zero requests")
        last_session = day.session
        if (not isinstance(day.request, Integral) or not isinstance(day.deposited, Integral)
                or not 0 <= day.deposited <= max(day.request, 0)
                or len(day.net_sold) != len(day.free_cash)
                or any(not isinstance(v, Integral) or v < 0 for v in (*day.net_sold, *day.free_cash))):
            raise ValueError("Invalid P00 cash ledger amounts or sleeve alignment")
        if day.request <= 0:
            episode_start = None
            continue
        if episode_start is None:
            episode_start = day.session
        if day.session - episode_start >= 5 or day.index_return5 is None:
            continue
        if not isfinite(day.index_return5):
            raise ValueError("Expected a finite mature index return")
        evaluable.add(episode_start)
        extra = min(day.request - day.deposited, sum(min(a, b) for a, b in zip(day.net_sold, day.free_cash)))
        if extra < 1 or day.index_return5 >= 0 or episode_start in qualified:
            continue
        qualified.add(episode_start)
        if not selected or day.session >= selected[-1][1] + 5:
            selected.append((episode_start, day.session, extra))
    return len(evaluable), selected


def sale_cash_gate(days_by_phase):
    if set(days_by_phase) != {0, 1} or any(days_by_phase[p] is None for p in (0, 1)):
        return "BLOCKED_DATA"
    evidence = [sale_cash_evidence(days_by_phase[p]) for p in (0, 1)]
    if any(count < 2 for count, _ in evidence):
        return "INSUFFICIENT_EVENTS"
    return "ELIGIBLE" if all(len(selected) >= 2 for _, selected in evidence) else "GATE_NOT_MET"

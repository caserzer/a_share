"""Evaluate the registered signal gates on D3 summaries, without access to returns outside D3."""

from itertools import product
from math import isfinite

CELLS = tuple(product((0, 1), (1, 2), ("ridge", "h5")))


def signal_gate(name, rows, policy):
    """Rows are keyed by (phase, segment 1/2, leg); rates use shared rotation counts."""
    required = {"timing": ("sym", "lag"), "downside": ("sym", "semi"), "asymmetric": ("sym",)}
    if name not in required:
        raise ValueError("Unknown D3 gate")
    if set(rows) != set(CELLS) or any(not rows[k]["inputs_complete"] for k in CELLS):
        return "BLOCKED_DATA"
    floor = policy["event_cell_min_distinct_tightenings_per_signal_leg"]
    for row in rows.values():
        if any(row[s + "_events"] < floor for s in required[name]):
            return "INSUFFICIENT_EVENTS"
        if name == "downside" and min(row["up_opportunities"], row["down_opportunities"]) <= 0:
            return "INSUFFICIENT_EVENTS"
    weights = policy["leg_weights"]
    decisions = []
    for phase, segment in product((0, 1), (1, 2)):
        legs = {leg: rows[phase, segment, leg] for leg in weights}
        if name == "asymmetric":
            values = [legs[k]["sym_mean_return"] for k in ("ridge", "h5")]
            if not all(isfinite(v) for v in values):
                return "BLOCKED_DATA"
            decisions.append(values[0] < 0 < values[1])
        elif name == "timing":
            gap = sum(weights[k] * (r["sym_median_mdd"] - r["lag_median_mdd"]) for k, r in legs.items())
            if not isfinite(gap):
                return "BLOCKED_DATA"
            decisions.append(gap > 0)
        else:
            changes = []
            for outcome, denom in (("up_false", "up_opportunities"), ("down_hit", "down_opportunities")):
                for r in legs.values():
                    counts = [r[s + "_" + outcome] for s in ("sym", "semi")]
                    if not all(0 <= n <= r[denom] for n in counts):
                        raise ValueError("Signal event count exceeds eligible rotation count")
                changes.append(sum(weights[k] * (r["semi_" + outcome] - r["sym_" + outcome]) / r[denom]
                                   for k, r in legs.items()))
            decisions.append(changes[0] < 0 and changes[1] >= 0)
    return "ELIGIBLE" if all(decisions) else "GATE_NOT_MET"

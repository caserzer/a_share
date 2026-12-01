"""Shared phase-account open clearing, with pre-restriction EP48 order audit."""

import numpy as np
from broker47 import split_order, Gap
from registration_contract import audit_net_order


def clear(intents, pos, cash, px, buy, sell, star, date, symbols, *, feedback=True):
    deltas = {j: v.copy() for j, v in intents.items() if np.any(v)}
    for attempt in range(80):
        after = cash.copy()
        fills = {}
        for j, v in deltas.items():
            if not np.isfinite(px[j]) or px[j] <= 0:
                raise Gap(f"unpriced clearing request {symbols[j]}")
            flow, ext, fees, phasefee = split_order(
                v, pos[:, j].sum(), px[j], date, buy[j], sell[j], star[j]
            )
            fills[j] = flow, ext, fees, phasefee
            after -= flow * px[j] + phasefee
        if not feedback or after.min() >= -1e-7:
            return after, fills, deltas
        for p in np.flatnonzero(after < -1e-7):
            spend = sum(max(0, v[p]) * px[j] for j, v in deltas.items())
            if spend <= 0:
                raise Gap("unfunded minimum fee on residual sale")
            active = [j for j, v in deltas.items() if v[p] > 0 and fills[j][0][p] > 0]
            if attempt >= 3 and active:
                j = max(active, key=lambda k: (fills[k][0][p] * px[k], symbols[k]))
                step = 1 if star[j] else 100
                cut = step * max(1, int(np.ceil((-after[p] + 5) / (step * px[j]))))
                deltas[j][p] = max(0, min(deltas[j][p], fills[j][0][p]) - cut)
            else:
                scale = max(0, 1 + (after[p] - 5) / spend)
                for v in deltas.values():
                    if v[p] > 0:
                        v[p] *= scale
    raise ArithmeticError(("cash feedback failed", date, after))


def directed(v, canbuy, cansell):
    return np.maximum(v, 0) * canbuy + np.minimum(v, 0) * cansell


def audit(plan, submitted, after_cash, external, px, buy, sell, inventory):
    permitted = directed(np.maximum(plan, -inventory), buy, sell)
    adjusted = directed(after_cash, buy, sell)
    return audit_net_order(
        plan.sum(), permitted.sum(), adjusted.sum(), external.sum(), px
    )

"""Replay public registered arms with dated corporate actions and immutable close orders."""

from collections import defaultdict
import json
import numpy as np
import pandas as pd
from inputs49 import parent, contract as c, OUT
from portfolio49 import (
    legs,
    rotation,
    close_choices,
    targets,
    freeze,
    settle,
    open_clear,
    commission_parts,
    cents,
)
from followup_contract import (
    CorridorTransferState,
    evaluate_corridor_close,
    withhold_and_split_tranche,
    release_earmark_at_rotation,
)

SCHEMA = {
    "daily": "i date nav cash receivable stock_value positions fee buy sell plan tradable matched trades min_triggers unpriced",
    "orders": "i j price plan tradable matched off_plan_signed external commission transfer stamp base_external base_fee topup_offplan_delta",
    "allocations": "i phase j plan flow external fee",
    "frozen": "i signal_i phase j prior limit_cents base_demand base_cross base_ext final_cross final_ext rank ideal cap",
    "constraints": "i j cause shares amount",
    "selections": "i phase j rank due planned_cny",
    "skipped": "i phase j rank min_lot_value cap",
    "empty": "i phase count plan",
    "sleeves": "i phase cash earmark receivable stock_value reserve_cents",
    "custody": "i phase j shares pending due",
    "actions": "i phase j kind amount",
    "transfers": "i phase event cents",
}


def replay(m, groups, arm, cap, seg, phase=0, variant="base"):
    arch, mode = arm.split("_", 1)
    if arch == "B":
        mode = "full"
    fee_rate = 0.00012 if variant == "tariff" else 0.0003
    mult = {"cap15": 1.5, "cap25": 2.5}.get(variant, 2.0)
    sealed = mode in ("sealed", "full")
    windows = parent.SEG["300"]
    first, last = (windows[0][0], windows[1][1]) if seg == 0 else windows[seg - 1]
    a, b = parent.DAYS.get_indexer(pd.to_datetime([first, last]))
    path = OUT / "arms" / arm / str(cap) / variant / str(phase) / str(seg)
    path.mkdir(parents=True, exist_ok=True)
    ledger = {k: [] for k in SCHEMA}
    layout = legs(arch)
    cash = np.array([cap * w / s for _, s, _, w in layout for _ in range(s)])
    n = len(cash)
    zero = np.zeros(n)
    pos = np.zeros((n, len(m.symbols)), dtype=int)
    due = np.zeros_like(pos)
    pending = np.zeros_like(pos)
    claims = zero.copy()
    record = {}
    pay, listing = defaultdict(list), defaultdict(list)
    recdates = defaultdict(set)
    for items in m.actions.values():
        for j, r, *_ in items:
            recdates[r].add(j)
    clear = open_clear(fee_rate)
    allow = np.ones(len(m.symbols), bool)
    ridge_s = layout[0][1]
    band = variant == "band"
    corridor = CorridorTransferState(
        ridge_earmarked_cents=(0,) * ridge_s, h5_earmarked_cents=(0,) * (n - ridge_s)
    )

    def earmarks():
        return (
            np.array(corridor.ridge_earmarked_cents + corridor.h5_earmarked_cents) / 100
        )

    def action(j, kind, v):
        ledger["actions"].extend((i, p, j, kind, v[p]) for p in np.flatnonzero(v))

    def constraint(j, kind, q, price):
        if q:
            ledger["constraints"].append((i, j, kind, q, abs(q) * price))

    status = "complete"
    try:
        for i in range(a, b + 1):
            date = str(parent.DAYS[i].date())
            signal = str(parent.DAYS[i - 1].date())
            close = m.cl[i - 1]
            px = m.op[i]
            mark = px if i == b else m.cl[i]
            active = rotation(arch, phase, i, a, b)
            g = groups.get(i)
            equity = cash + claims + (pos + pending) @ np.nan_to_num(close)
            choices, skipped = close_choices(
                arch,
                mode != "raw",
                active,
                g,
                pos,
                equity,
                close,
                m.star,
                mult,
                fee_rate,
                date,
            )
            ledger["skipped"].extend((i, *row) for row in skipped)
            for p, (_, k, names) in choices.items():
                if len(names) < k:
                    ledger["empty"].append(
                        (i, p, k - len(names), (k - len(names)) * equity[p] / k)
                    )
            reserves = np.zeros(n, int)
            if sealed:
                prior, _, closing_goals = targets(
                    choices,
                    pos,
                    due,
                    i,
                    cash,
                    claims,
                    pending,
                    close,
                    allow,
                    allow,
                    date,
                    fee_rate,
                )
                base, final = freeze(
                    m,
                    cash,
                    pos,
                    close,
                    closing_goals,
                    prior,
                    signal,
                    date,
                    mult,
                    fee_rate,
                    mode == "full",
                )
                reserves = np.asarray(final.reserved_cents)
                base_by = {o.security: o for o in base.orders}
                final_by = {o.security: o for o in final.orders}
                # Compare legal close-priced orders before and after excluding concurrent sale receipts.
                for j, v in prior.items():
                    if not np.any(v):
                        continue
                    initial = c._broker_order(
                        j, v, tuple(pos[:, j]), round(close[j] * 100), m.star[j]
                    )
                    bo = base_by.get(j)
                    before = np.array(initial.external) + initial.crossed
                    after = (np.array(bo.external) + bo.crossed) if bo else zero
                    constraint(
                        j,
                        "reserve_buy_trim",
                        (np.maximum(before, 0) - np.maximum(after, 0))
                        .clip(min=0)
                        .sum(),
                        close[j],
                    )
                for j in set(prior) | set(final_by):
                    bo, fo = base_by.get(j), final_by.get(j)
                    for p in range(n):
                        goal = closing_goals.get((p, j))
                        demand = prior.get(j, zero)[p]
                        if not (
                            goal or demand or (fo and (fo.crossed[p] or fo.external[p]))
                        ):
                            continue
                        ledger["frozen"].append(
                            (
                                i,
                                i - 1,
                                p,
                                j,
                                pos[p, j],
                                round(close[j] * 100),
                                demand,
                                bo.crossed[p] if bo else 0,
                                bo.external[p] if bo else 0,
                                fo.crossed[p] if fo else 0,
                                fo.external[p] if fo else 0,
                                goal[2] if goal else 0,
                                goal[1] if goal else 0,
                                goal[1] * mult if goal else 0,
                            )
                        )
            # The overnight event clock is strictly after the seal.
            if i in m.conversions:
                old, new, ratio = m.conversions[i]
                v = pos[:, old].copy()
                if v.any():
                    credit = parent.allocate(
                        int(np.floor(v.sum() * ratio + 1e-8)), v
                    ).astype(int)
                    pos[:, new] += credit
                    due[:, new] = np.where(
                        v, np.maximum(due[:, new], due[:, old]), due[:, new]
                    )
                    pos[:, old] = 0
                    action(old, "conversion_out", -v)
                    action(new, "conversion_in", credit)
            for j in np.flatnonzero((pos + pending).sum(axis=0)):
                if (
                    j not in m.sourced
                    or (i, j) in m.unresolved
                    or (
                        m.factor_jump[i, j]
                        and (i, j) not in m.covered
                        and (i, j) not in m.rights
                    )
                ):
                    raise parent.Gap(f"unresolved corporate action {m.symbols[j]}")
                if not np.isfinite([px[j], mark[j]]).all():
                    raise parent.Gap(f"missing held valuation {m.symbols[j]}")
            for j, r, div, payday, ratio, listday in m.actions.get(i, []):
                v = record.get((r, j))
                if v is None or not v.any():
                    continue
                if div:
                    earned = v * div
                    claims += earned
                    pay[payday].append((j, earned))
                    action(j, "cash_entitlement", earned)
                if ratio:
                    credit = parent.allocate(
                        int(np.floor(v.sum() * ratio + 1e-8)), v
                    ).astype(int)
                    pending[:, j] += credit
                    listing[listday].append((j, credit))
                    action(j, "share_entitlement", credit)
            for j, v in listing.pop(i, []):
                pos[:, j] += v
                pending[:, j] -= v
                action(j, "listed_shares", v)
            if band:
                # Only pre-existing settled cash beyond frozen reserves is disposable.
                for p in active:
                    leg, local = ("ridge", p) if p < ridge_s else ("h5", p - ridge_s)
                    corridor, amt = release_earmark_at_rotation(corridor, leg, local)
                    cash[p] += amt / 100
                    if amt:
                        ledger["transfers"].append((i, p, "released", amt))
                for p, (h, k) in active.items():
                    if i < a + h or corridor.direction != (
                        "ridge_to_h5" if p < ridge_s else "h5_to_ridge"
                    ):
                        continue
                    corridor, amt, parts = withhold_and_split_tranche(
                        corridor, int(cents(cash)[p] - reserves[p])
                    )
                    cash[p] -= amt / 100
                    if amt:
                        ledger["transfers"].append((i, p, "withheld", amt))
            if arch == "M2":
                choices, _ = close_choices(
                    arch,
                    False,
                    active,
                    g,
                    pos,
                    equity,
                    close,
                    m.star,
                    mult,
                    fee_rate,
                    date,
                )
            plan, intent, goals = targets(
                choices,
                pos,
                due,
                i,
                cash,
                claims,
                pending,
                px,
                m.buy[i],
                m.sell[i],
                date,
                fee_rate,
            )

            if sealed:
                before = settle(m, i, base, cash, pos)
                actual = before if base is final else settle(m, i, final, cash, pos)
                fills = {}
                for o in final.orders:
                    j = o.security
                    if tuple(pos[:, j]) != o.closing_inventory:
                        constraint(
                            j, "action_cancel", sum(o.external), o.limit_cents / 100
                        )
                        constraint(
                            j,
                            "internal_action_cancel",
                            sum(max(q, 0) for q in o.crossed),
                            o.limit_cents / 100,
                        )
                        continue
                    q = actual.external_shares[j]
                    ext = np.asarray(o.external) if q else zero
                    flows = np.array([actual.flows.get((p, j), 0) for p in range(n)])
                    fees = commission_parts(abs(q) * px[j], date, q > 0, fee_rate)
                    assert round(sum(fees) * 100) == actual.fees_cents[j]
                    phasefee = parent.allocate(actual.fees_cents[j], abs(ext)) / 100
                    fills[j] = flows, ext, fees, phasefee
                    net = sum(o.external)
                    stale = tuple(pos[:, j]) != o.closing_inventory
                    if net and q != net:
                        reason = (
                            "action_cancel"
                            if stale
                            else "direction_block"
                            if not (m.buy[i, j] if net > 0 else m.sell[i, j])
                            else "limit"
                        )
                        constraint(j, reason, net, px[j])
                    cross = sum(max(v, 0) for v in o.crossed)
                    if cross and (
                        stale
                        or not (m.buy[i, j] and m.sell[i, j])
                        or round(px[j] * 100) != o.limit_cents
                    ):
                        constraint(j, "internal_cross_cancel", cross, px[j])
                cash += (np.array(actual.cash_cents) - cents(cash)) / 100
            else:
                cash, fills, _ = clear(
                    intent, pos, cash, px, m.buy[i], m.sell[i], m.star, date, m.symbols
                )
            totals = np.zeros(8)
            for j in sorted(set(plan) | set(fills)):
                flow, ext, fees, pfee = fills.get(
                    j, (zero, zero, (0.0, 0.0, 0.0), zero)
                )
                v = plan.get(j, zero)
                q = int(sum(ext))
                directed = (
                    np.maximum(v, 0) * m.buy[i, j]
                    + np.minimum(np.maximum(v, -pos[:, j]), 0) * m.sell[i, j]
                )
                base_q = before.external_shares.get(j, 0) if sealed else q
                base_fee = before.fees_cents.get(j, 0) / 100 if sealed else sum(fees)
                audit = c.audit_net_order(
                    v.sum(),
                    directed.sum(),
                    q,
                    q,
                    px[j],
                    same_state_base_external_shares=base_q,
                )
                ledger["orders"].append(
                    (
                        i,
                        j,
                        px[j],
                        audit.plan,
                        audit.tradable,
                        audit.filled,
                        audit.off_plan_signed,
                        q,
                        *fees,
                        base_q,
                        base_fee,
                        audit.topup_off_plan_delta_signed,
                    )
                )
                for p in np.flatnonzero(abs(flow) + abs(ext) + abs(v)):
                    ledger["allocations"].append(
                        (i, p, j, v[p], flow[p], ext[p], pfee[p])
                    )
                pos[:, j] += np.array(flow, dtype=int)
                totals += (
                    sum(fees),
                    max(0, q) * px[j],
                    max(0, -q) * px[j],
                    audit.plan,
                    audit.tradable,
                    audit.filled,
                    int(q != 0),
                    int(q != 0 and round(abs(q) * px[j] * fee_rate, 2) < 5),
                )
            for (p, j), (mat, ideal, rank, k) in goals.items():
                renew = (
                    arch != "M2"
                    or m.sell[i, j]
                    or (due[p, j] <= i and choices[p][0] == 5)
                )
                purchased = j in fills and fills[j][0][p] > 0
                if pos[p, j] > 0 and (renew or purchased):
                    due[p, j] = mat
                ledger["selections"].append((i, p, j, rank, mat, ideal))
            for j, val in pay.pop(i, []):
                cash += val
                claims -= val
                action(j, "cash_payment", val)
            for j in recdates.get(i, []):
                record[i, j] = pos[:, j].copy()
            if pos.min() < 0 or pending.min() < 0 or cash.min() < -0.000001:
                raise ArithmeticError(("invalid post-trade position", i))
            ids = np.flatnonzero((pos + pending).sum(axis=0))
            if not np.isfinite(mark[ids]).all():
                raise parent.Gap("unpriced close")
            stock = (pos + pending)[:, ids] @ mark[ids]
            idle = earmarks()
            nav = (cash + claims + stock + idle).sum()
            if band:
                by_sleeve = cash + claims + stock + idle
                corridor = evaluate_corridor_close(
                    corridor,
                    round(by_sleeve[:ridge_s].sum() * 100),
                    round(by_sleeve[ridge_s:].sum() * 100),
                )
            ledger["daily"].append(
                (
                    i,
                    date,
                    nav,
                    (cash + idle).sum(),
                    claims.sum(),
                    stock.sum(),
                    len(ids),
                    *totals,
                    0,
                )
            )
            ledger["sleeves"].extend(
                (i, p, cash[p], idle[p], claims[p], stock[p], reserves[p])
                for p in range(n)
            )
            ledger["custody"].extend(
                (i, p, j, pos[p, j], pending[p, j], due[p, j])
                for p, j in zip(*np.nonzero(pos + pending))
            )
    except parent.Gap as exc:
        status = f"{date}: {exc}"
    days = len(ledger["daily"])
    for table, cols in SCHEMA.items():
        parent.save_rows(path, table, ledger.pop(table), cols)
    info = dict(
        arm=arm,
        capital=cap,
        segment=seg,
        phase=phase,
        variant=variant,
        status=status,
        expected=int(b - a + 1),
        days=days,
    )
    (path / "status.json").write_text(json.dumps(info) + "\n")
    print(info, flush=True)

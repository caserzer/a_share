"""EP48 historical CNY accounts. All sleeves settle through one external order per name."""

from collections import defaultdict
from types import SimpleNamespace
import json
import sys

import numpy as np
import pandas as pd
from f0 import ROOT, E47, OUT as F0

sys.path[:0] = [str(E47 / "execution_r2/code"), str(ROOT / "code")]
from broker47 import Market as Market
from broker47 import DAYS, SEG, allocate, charges, Gap
from registration_contract import select_carveout, relay_order
from orders48 import clear, audit

RESULT = ROOT / "execution_r2/results"
ZERO = (0.0, 0.0, 0.0)


def frames(m):
    raw = pd.read_parquet(F0 / "universe.parquet")
    groups = {}
    for i, g in raw.groupby("entry_idx"):
        g = g.copy()
        g.index = m.symbols.get_indexer(g.instrument)
        assert g.index.min() >= 0
        g["blend"] = 0.7 * g.A.rank() + 0.3 * g.score.rank()
        groups[i] = SimpleNamespace(
            ridge=list(g.sort_values("r").index),
            alpha=list(g.sort_values("q").index),
            blend=list(g.sort_values(["blend", "instrument"], ascending=False).index),
            r=g.r.to_dict(),
            q=g.q.to_dict(),
            liq=g.ami_ok.to_dict(),
            adv=g.adv_ok.to_dict(),
            low=((g.n_ami >= 30) & (3 * g.rank_ami <= g.n_ami)).to_dict(),
            stratum=g.stratum.to_dict(),
        )
    return groups


def layout(arm, capital):
    if arm.startswith("M2"):
        return np.array([10] * 10 + [5] * 5), np.array(
            [capital * 0.7 / 10] * 10 + [capital * 0.3 / 5] * 5
        )
    h = 5 if arm == "H5_T10" else 10
    return np.full(h, h), np.full(h, capital / h)


def buffered(ranks, held, k, bound):
    keep = [j for j in ranks[:bound] if j in held][:k]
    seen = set(keep)
    return (keep + [j for j in ranks if j not in seen])[:k]


def choose(arm, h, g, held):
    n = len(g.r)
    k = n // 10
    if h == 5:
        k = 10
        sat = g.alpha
        bound = min(n, max(10, (15 * n + 99) // 100))
        if arm.startswith("M2_liq"):
            kept = [j for j in sat[:bound] if j in held and g.liq[j]][:k]
            pool = sat[:10] if arm.endswith("strict_top10_cash") else sat
            add = [j for j in pool if g.liq[j] and j not in kept]
            return (kept + add)[:k], [], k
        return buffered(sat, held, k, bound), [], k
    if arm in ("B", "B_unfilt", "B_exit5", "S1_low_only", "S1_adv_two_thirds"):
        mask = (
            g.low
            if arm == "S1_low_only"
            else g.adv
            if arm == "S1_adv_two_thirds"
            else g.liq
        )
        choice, alpha = select_carveout(
            n, g.r, g.q, mask, held, arm not in ("B_unfilt", "B_exit5")
        )
        return choice, alpha, k
    return (
        buffered(
            g.blend if arm == "B_lin" else g.ridge, held, k, (135 * k + 99) // 100
        ),
        [],
        k,
    )


def plan_open(
    arm,
    horizons,
    i,
    a,
    b,
    g,
    pos,
    due,
    cash,
    claims,
    pending,
    px,
    buy,
    sell,
    date,
    *,
    early=None,
    relay=None,
):
    count = len(horizons)

    def vector():
        return np.zeros(count)

    plan = defaultdict(vector)
    intents = defaultdict(vector)
    goals = {}
    unpriced = []
    expired = (pos > 0) & (due <= i)
    early = early or {}
    for (p, j, origin), qty in early.items():
        if origin + 5 <= i and qty > 0:
            # Other retained shares in this security can have a later due date.
            if not expired[p, j]:
                intents[j][p] -= qty
                plan[j][p] -= qty
    for p, j in zip(*np.where(expired)):
        plan[j][p] -= pos[p, j]
        intents[j][p] -= pos[p, j]
    for p, h in enumerate(horizons):
        phase = p - 10 if count == 15 and p >= 10 else p
        if phase != (i - a) % h or i + h > b or g is None:
            continue
        held = set(np.flatnonzero(pos[p] > 0))
        choice, alpha, k = choose(arm, h, g, held)
        if not k:
            continue
        # Outstanding forced sales retain priority at the normal rotation.
        overdue = (
            {
                j: sum(
                    v
                    for (ph, s, origin), v in early.items()
                    if ph == p and s == j and origin + 5 <= i
                )
                for j in held
            }
            if early
            else {}
        )
        sellvar = (
            0.0003
            + (0.001 if date < "2023-08-28" else 0.0005)
            + (0.00002 if date < "2022-04-29" else 0.00001)
        )
        buyvar = 0.0003 + (0.00002 if date < "2022-04-29" else 0.00001)
        value = pos[p] * np.nan_to_num(px)
        wealth = cash[p] + value.sum() + np.nansum(pending[p] * px) + claims[p]
        locked = (pos[p] > 0) & (~expired[p] | ~sell)
        allowed = sum(buy[j] and not locked[j] for j in choice)
        share = allowed / k
        free = cash[p] + value[expired[p] & sell].sum() * (1 - sellvar)
        per = (
            min(
                (free + value[locked].sum()) / (1 + buyvar * share),
                free / (max(share, 1e-12) * (1 + buyvar)),
            )
            / k
        )
        if h == 5:  # Exact-inventory B10/H5, funded from available sleeve assets.
            chosen = set(choice)
            sales = sum(value[j] for j in held - chosen if expired[p, j] and sell[j])
            unavailable = sum(
                value[j] for j in held - chosen if not expired[p, j] or not sell[j]
            )
            per = max(0, (cash[p] + value.sum() - unavailable) / k)

            def affordable(target):
                bal = cash[p] + sales * (1 - sellvar)
                for j in choice:
                    delta = target - value[j]
                    if delta > 0 and buy[j]:
                        bal -= delta * (1 + buyvar)
                    if delta < 0 and sell[j]:
                        bal -= delta * (1 - sellvar)
                return bal >= 0

            if not affordable(per):
                lo, hi = 0.0, per
                for _ in range(22):
                    mid = (lo + hi) / 2
                    if affordable(mid):
                        lo = mid
                    else:
                        hi = mid
                per = lo
        comparable = set()
        if arm == "B":
            comparable = set(choose("B_unfilt", h, g, held)[0])
        for j in choice:
            role = (
                ("alpha_pure" if g.r[j] > k else "alpha_shared")
                if j in alpha
                else (
                    "ridge_added"
                    if arm == "B" and j not in comparable
                    else "ridge_core"
                )
            )
            goals[p, j] = (role, j in alpha, i + h, wealth / k, per)
            if not np.isfinite(px[j]) or px[j] <= 0:
                unpriced.append((p, j, wealth / k))
                continue
            plan[j][p] = wealth / k / px[j] - pos[p, j]
            if overdue.get(j, 0):
                intents[j][p] = -overdue[j]
            elif locked[j] and h != 5:
                intents[j][p] = 0.0
            else:
                intents[j][p] = per / px[j] - pos[p, j]
    for p, j, qty, budget in relay or []:
        plan[j][p] += qty
        # The sealed order may only shrink; reserve this receipt's budget including costs.
        if np.isfinite(px[j]) and px[j] > 0:
            intents[j][p] += qty
    return plan, intents, goals, unpriced


def save_rows(path, name, rows, cols):
    pd.DataFrame.from_records(rows, columns=cols.split()).to_parquet(
        path / (name + ".parquet"), index=False, compression="zstd"
    )


def replay(m, groups, arm, capital, seg):
    a, b = DAYS.get_indexer(pd.to_datetime(SEG["300"][seg - 1]))
    hs, cash = layout(arm, capital)
    n = len(hs)
    pos = np.zeros((n, len(m.symbols)))
    due = np.zeros_like(pos, dtype=int)
    pending = np.zeros_like(pos)
    claims = np.zeros(n)
    record = {}
    record_early = {}
    recdates = defaultdict(set)
    payments = defaultdict(list)
    listings = defaultdict(list)
    for items in m.actions.values():
        for j, r, *_ in items:
            recdates[r].add(j)
    early = {}
    sealed_sells = {}
    bindings = {}
    tickets = defaultdict(list)
    relaylog = []
    roles = {}
    daily = []
    orders = []
    alloc = []
    actions = []
    holdings = []
    targets = []
    direct = []
    direct_sets = []
    states = []
    stocks = []
    missing = []
    oldnav = capital
    path = RESULT / "books" / arm / str(capital) / str(seg)
    path.mkdir(parents=True, exist_ok=True)
    bridge = arm == "M2" and capital == 20000000
    detail = capital == 20000000 and arm in ("B", "B_unfilt")

    def action(j, kind, amount, owners):
        for p in np.flatnonzero(amount):
            actions.append((i, p, j, kind, amount[p], owners[p]))

    try:
        for i in range(a, b + 1):
            date = str(DAYS[i].date())
            px = m.op[i]
            mark = m.op[i] if i == b else m.cl[i]
            if i in m.conversions:
                old, new, ratio = m.conversions[i]
                shares = pos[:, old].copy()
                if shares.sum():
                    credits = allocate(
                        int(np.floor(shares.sum() * ratio + 1e-8)), shares
                    )
                    action(old, "conversion_out", -shares, shares)
                    action(new, "conversion_in", credits, shares)
                    pos[:, new] += credits
                    pos[:, old] = 0
                    due[:, new] = np.where(
                        shares > 0, np.maximum(due[:, new], due[:, old]), due[:, new]
                    )
                    for p in np.flatnonzero(shares):
                        roles[p, new] = roles.get((p, old), "ridge_core")
                    for key, qty in list(early.items()):
                        p, j, origin = key
                        if j == old:
                            del early[key]
                            converted = int(
                                allocate(
                                    int(credits[p]), np.array([qty, shares[p] - qty])
                                )[0]
                            )
                            if converted:
                                early[p, new, origin] = converted
            for j in np.flatnonzero((pos + pending).sum(axis=0) > 0):
                if (
                    j not in m.sourced
                    or (i, j) in m.unresolved
                    or (
                        m.factor_jump[i, j]
                        and (i, j) not in m.covered
                        and (i, j) not in m.rights
                    )
                ):
                    raise Gap(f"unresolved corporate action {m.symbols[j]}")
                if not np.isfinite(px[j]) or not np.isfinite(mark[j]):
                    raise Gap(f"held valuation missing {m.symbols[j]}")
            for j, r, div, pay, ratio, listing in m.actions.get(i, []):
                shares = record.get((r, j))
                if shares is None or not shares.sum():
                    continue
                if div:
                    val = shares * div
                    claims += val
                    payments[pay].append((j, val))
                    action(j, "cash_entitlement", val, shares)
                if ratio:
                    val = allocate(int(np.floor(shares.sum() * ratio + 1e-8)), shares)
                    early_bonus = []
                    for p in np.flatnonzero(val):
                        origins = record_early.get((r, j, p), [])
                        if origins:
                            weights = np.array(
                                [q for _, q in origins]
                                + [shares[p] - sum(q for _, q in origins)]
                            )
                            assert weights.min() >= 0
                            for (origin, _), amount in zip(
                                origins, allocate(int(val[p]), weights)
                            ):
                                if amount:
                                    early_bonus.append((p, origin, int(amount)))
                    pending[:, j] += val
                    listings[listing].append((j, val, early_bonus))
                    action(j, "share_entitlement", val, shares)
            for j, val, early_bonus in listings.pop(i, []):
                pos[:, j] += val
                pending[:, j] -= val
                action(j, "listed_shares", val, val)
                for p, origin, qty in early_bonus:
                    early[p, j, origin] = early.get((p, j, origin), 0) + qty
            if bridge:
                for p in range(n):
                    states.append((i, p, cash[p], claims[p]))
                    stocks.extend(
                        (i, p, j, pos[p, j], due[p, j], pending[p, j])
                        for j in np.flatnonzero(pos[p] + pending[p])
                    )
            today_tickets = tickets.pop(i, [])
            relay = []
            for p, j, qty, budget, origin in today_tickets:
                if not np.isfinite(px[j]) or px[j] <= 0:
                    relaylog.append((i, p, j, origin, "missing_quote", qty, 0, budget))
                    continue
                fee = lambda v, s: round(100 * sum(charges(v / 100, date, True)))
                # Affordability at the opening quote leaves the sealed maximum unchanged.
                safe = relay_order(
                    str(j),
                    i - 1,
                    origin + 10,
                    b,
                    budget,
                    int(round(px[j] * 100)),
                    star=m.star[j],
                    buy_fee_cents=fee,
                )
                allowed = min(qty, safe.shares if safe else 0)
                if allowed:
                    relay.append((p, j, allowed, budget))
                relaylog.append((i, p, j, origin, "submitted", qty, allowed, budget))
            g = groups.get(i)
            eligible_sells = {
                key: min(early.get(key, 0), qty)
                for key, qty in sealed_sells.items()
                if early.get(key, 0) > 0
            }
            plan, intents, goals, gaps = plan_open(
                arm,
                hs,
                i,
                a,
                b,
                g,
                pos,
                due,
                cash,
                claims,
                pending,
                px,
                m.buy[i],
                m.sell[i],
                date,
                early=eligible_sells,
                relay=relay,
            )
            missing.extend((i, p, j, v) for p, j, v in gaps)
            after, fills, shrunk = clear(
                intents, pos, cash, px, m.buy[i], m.sell[i], m.star, date, m.symbols
            )
            if detail and arm == "B" and g is not None:
                cp, ci, cg, _ = plan_open(
                    "B_unfilt",
                    hs,
                    i,
                    a,
                    b,
                    g,
                    pos,
                    due,
                    cash,
                    claims,
                    pending,
                    px,
                    m.buy[i],
                    m.sell[i],
                    date,
                )
                _, cf, _ = clear(
                    ci, pos, cash, px, m.buy[i], m.sell[i], m.star, date, m.symbols
                )
                for p, j in sorted(set(goals) | set(cg)):
                    flow = fills[j][0][p] if j in fills else 0
                    off_flow = cf[j][0][p] if j in cf else 0
                    ext = sum(fills[j][1]) if j in fills else 0
                    off_ext = sum(cf[j][1]) if j in cf else 0
                    direct_sets.append(
                        (
                            i,
                            p,
                            j,
                            goals.get((p, j), ("absent",))[0],
                            cg.get((p, j), ("absent",))[0],
                            g.stratum[j],
                            g.r[j],
                            g.q[j],
                            pos[p, j],
                            flow,
                            off_flow,
                            ext,
                            off_ext,
                            px[j],
                        )
                    )
                for (p, j), (_, is_alpha, _, _, _) in cg.items():
                    if not is_alpha or g.liq[j]:
                        continue
                    flow = fills[j][0][p] if j in fills else 0
                    other = cf[j][0][p] if j in cf else 0
                    ext = sum(fills[j][1]) if j in fills else 0
                    direct.append(
                        (
                            i,
                            p,
                            j,
                            g.stratum[j],
                            (p, j) in goals,
                            goals.get((p, j), ("absent",))[0],
                            pos[p, j],
                            flow,
                            other,
                            ext,
                            px[j],
                            cp[j][p],
                        )
                    )
            cash = after
            zero = np.zeros(n)
            fees_total = buys = sells = 0.0
            full = tradable = real = cashtrim = lot = extra = 0.0
            trades = minima = 0
            for j in sorted(set(plan) | set(fills)):
                if not np.isfinite(px[j]) or px[j] <= 0:
                    continue
                flow, ext, fees, pfee = fills.get(j, (zero, zero, ZERO, zero))
                fees = np.asarray(fees)
                row = audit(
                    plan.get(j, zero),
                    intents.get(j, zero),
                    shrunk.get(j, zero),
                    ext,
                    px[j],
                    m.buy[i, j],
                    m.sell[i, j],
                    pos[:, j],
                )
                full += row.plan
                tradable += row.tradable
                real += row.filled
                cashtrim += row.tradable - row.after_cash
                lot += row.after_cash - row.filled
                extra += abs(row.off_plan_signed)
                net = ext.sum()
                fees_total += fees.sum()
                buys += max(0, net) * px[j]
                sells += max(0, -net) * px[j]
                trades += int(net != 0)
                minima += int(net != 0 and round(abs(net) * px[j] * 0.0003, 2) < 5)
                orders.append(
                    (
                        i,
                        j,
                        px[j],
                        row.plan,
                        row.tradable,
                        row.after_cash,
                        row.filled,
                        row.off_plan_signed,
                        net,
                        *fees,
                    )
                )
                for p in np.flatnonzero(
                    (
                        np.abs(flow)
                        + np.abs(intents.get(j, zero))
                        + np.abs(plan.get(j, zero))
                    )
                    > 1e-10
                ):
                    alloc.append(
                        (
                            i,
                            p,
                            j,
                            plan.get(j, zero)[p],
                            intents.get(j, zero)[p],
                            shrunk.get(j, zero)[p],
                            flow[p],
                            ext[p],
                            pfee[p],
                        )
                    )
                    if arm == "B_exit5" and flow[p] < 0:
                        sold = -flow[p]
                        for key in sorted(
                            [k for k in early if k[:2] == (p, j) and k[2] + 5 <= i],
                            key=lambda k: k[2],
                        ):
                            take = min(sold, early[key])
                            origin = key[2]
                            sold -= take
                            early[key] -= take
                            proceeds = round(
                                100 * (take * px[j] - pfee[p] * take / (-flow[p]))
                            )
                            dest = bindings.get(key)
                            if (
                                take
                                and key in eligible_sells
                                and dest is not None
                                and i + 1 < min(origin + 10, b)
                            ):
                                close = m.cl[i, dest]

                                def fee(v, s):
                                    return round(
                                        100
                                        * sum(
                                            charges(v / 100, str(DAYS[s].date()), True)
                                        )
                                    )

                                ticket = relay_order(
                                    str(dest),
                                    i,
                                    origin + 10,
                                    b,
                                    proceeds,
                                    int(round(close * 100))
                                    if np.isfinite(close) and close > 0
                                    else None,
                                    star=m.star[dest],
                                    buy_fee_cents=fee,
                                )
                                if ticket:
                                    tickets[ticket.session].append(
                                        (p, dest, ticket.shares, proceeds, origin)
                                    )
                                    relaylog.append(
                                        (
                                            i,
                                            p,
                                            dest,
                                            origin,
                                            "sealed_buy",
                                            ticket.shares,
                                            ticket.shares,
                                            proceeds,
                                        )
                                    )
                            if take:
                                relaylog.append(
                                    (
                                        i,
                                        p,
                                        j,
                                        origin,
                                        "confirmed_sale",
                                        take,
                                        take,
                                        proceeds,
                                    )
                                )
                            if not early[key]:
                                del early[key]
                            if sold <= 0:
                                break
                pos[:, j] += flow
            for (p, j), (role, alpha, maturity, value, funded) in goals.items():
                targets.append((i, p, j, role, value, funded))
                olddue = due[p, j]
                if pos[p, j] > 0 and (m.sell[i, j] or olddue <= i and hs[p] == 5):
                    due[p, j] = maturity
                    roles[p, j] = role
                flow = fills[j][0][p] if j in fills else 0
                if flow > 0:
                    due[p, j] = maturity
                    roles[p, j] = role
                    if (
                        arm == "B_exit5"
                        and alpha
                        and g.stratum[j] == "high"
                        and g.r[j] > (135 * (len(g.r) // 10) + 99) // 100
                    ):
                        early[p, j, i] = int(flow)
            for p, j, qty, budget, origin in today_tickets:
                if j in fills and fills[j][0][p] > 0:
                    due[p, j] = origin + 10
                    roles[p, j] = "ridge_relay"
                    relaylog.append(
                        (
                            i,
                            p,
                            j,
                            origin,
                            "filled_buy",
                            qty,
                            int(fills[j][0][p]),
                            budget,
                        )
                    )
            if arm == "B_exit5":
                # At close i, groups[i+1] contains scores known at this very close.
                later = groups.get(i + 1)
                if later is not None:
                    for p in range(n):
                        keys = sorted(
                            [k for k in early if k[0] == p and k[2] + 4 == i],
                            key=lambda k: m.symbols[k[1]],
                        )
                        available = (j for j in later.ridge if pos[p, j] == 0)
                        for key, dest in zip(keys, available):
                            bindings[key] = dest
                            relaylog.append(
                                (
                                    i,
                                    p,
                                    dest,
                                    key[2],
                                    "bound_candidate",
                                    key[1],
                                    early[key],
                                    0,
                                )
                            )
                sealed_sells = {
                    key: qty for key, qty in early.items() if key[2] + 5 <= i + 1
                }
                for (p, j, origin), qty in sealed_sells.items():
                    relaylog.append((i, p, j, origin, "sealed_sell", qty, qty, 0))
            for j, val in payments.pop(i, []):
                cash += val
                claims -= val
                action(j, "cash_payment", val, val)
            for j in recdates.get(i, []):
                record[i, j] = pos[:, j].copy()
                for (p, s, origin), qty in early.items():
                    if s == j:
                        record_early.setdefault((i, j, p), []).append((origin, qty))
            assert (
                np.array_equal(pos, np.rint(pos))
                and pos.min() >= 0
                and cash.min() >= -1e-6
            )
            ids = np.flatnonzero((pos + pending).sum(axis=0) > 0)
            if not np.isfinite(mark[ids]).all():
                raise Gap("closing valuation missing")
            stockvalue = np.sum((pos + pending)[:, ids] * mark[ids])
            nav = cash.sum() + stockvalue + claims.sum()
            if detail:
                for p, j in zip(*np.where(pos + pending > 0)):
                    holdings.append(
                        (
                            i,
                            p,
                            j,
                            pos[p, j],
                            pending[p, j],
                            mark[j],
                            roles.get((p, j), "ridge_core"),
                        )
                    )
            daily.append(
                (
                    i,
                    date,
                    nav,
                    cash.sum(),
                    claims.sum(),
                    stockvalue,
                    len(ids),
                    fees_total,
                    buys,
                    sells,
                    full,
                    tradable,
                    real,
                    cashtrim,
                    lot,
                    extra,
                    trades,
                    minima,
                    len(gaps),
                    nav - oldnav + fees_total,
                )
            )
            oldnav = nav
        status = "complete"
    except Gap as e:
        status = f"{date} {e}"
    for name, data, cols in [
        (
            "daily",
            daily,
            "i date nav cash receivable stock_value positions fee buy sell plan tradable matched cash_trim lot_difference off_plan trades min_triggers unpriced gross_pnl",
        ),
        (
            "orders",
            orders,
            "i j price plan tradable after_cash matched off_plan_signed external commission transfer stamp",
        ),
        ("allocations", alloc, "i phase j plan submitted after_cash flow external fee"),
        ("actions", actions, "i phase j kind amount owners"),
        ("targets", targets, "i phase j role ideal funded"),
        ("unpriced", missing, "i phase j target_value"),
    ]:
        save_rows(path, name, data, cols)
    if detail:
        save_rows(path, "holdings", holdings, "i phase j shares pending mark role")
    if arm == "B" and detail:
        save_rows(
            path,
            "direct",
            direct,
            "i phase j reason selected role prior flow off_flow ext price off_plan",
        )
        save_rows(
            path,
            "direct_sets",
            direct_sets,
            "i phase j role_on role_off stratum r q prior flow off_flow ext off_ext price",
        )
    if arm == "B_exit5":
        save_rows(
            path, "relay", relaylog, "i phase j origin event requested available cents"
        )
    if bridge:
        save_rows(path, "opening_cash", states, "i phase cash claims")
        save_rows(path, "opening_stock", stocks, "i phase j shares due pending")
    (path / "status.json").write_text(
        json.dumps(
            dict(
                arm=arm,
                capital=capital,
                segment=seg,
                status=status,
                days=len(daily),
                expected=int(b - a + 1),
            )
        )
        + "\n"
    )
    print(arm, capital, seg, len(daily), status, flush=True)

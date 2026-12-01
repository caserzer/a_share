"""RMB open auction approximation with real raw shares, external board lots and dated cash events."""

from base import *
from yuan_inputs import matrices
from collections import defaultdict
from m5_books import timing
import math


def cents(x):
    return int(math.floor(x * 100 + 0.500000001))


def allocate(n, weights):
    v = np.asarray(weights, float)
    if n <= 0 or v.sum() == 0:
        return np.zeros(len(v), int)
    v = n * v / v.sum()
    a = np.floor(v).astype(int)
    idx = np.argsort(a - v, kind="stable")
    a[idx[: n - a.sum()]] += 1
    return a


def lot(n, star, sell=False, inventory=0):
    n = int(math.floor(n + 1e-8))
    if sell and n >= inventory:
        return int(inventory)
    return (n if n >= 200 else 0) if star else (n // 100) * 100


def fees(value, buy, date, tariff):
    if not value:
        return (0, 0, 0)
    if tariff == "lot":
        return (cents(value * (0.001 if buy else 0.002)), 0, 0)
    comm = max(500, cents(0.0003 * value))
    if tariff == "min":
        return (comm, 0, 0)
    return (
        comm,
        (0 if buy else cents(value * (0.001 if date < "20230828" else 0.0005))),
        cents(value * (0.00002 if date < "20220429" else 0.00001)),
    )


def trade(m, src, grids, scope, start, end, capital, legs, tariff, detail):
    a, b = m.days.get_indexer(pd.to_datetime([start, end]))
    idx = full_index()
    phases = []
    cash = []
    books = []
    event = defaultdict(list)
    actions = []
    daily = []
    orders = []
    missing = []
    sleeves = []
    allocations = []
    for arm, weight in legs:
        h, seats, policy, grid = grids[arm]
        parts = allocate(cents(capital * weight), np.ones(h))
        for p in range(h):
            phases.append((arm, p, h, seats, policy, grid))
            cash.append(parts[p])
            books.append({})
    cash = np.array(cash, dtype="int64")
    previous = capital
    fmt = m.days.strftime("%Y%m%d")
    susp = src["halted"]
    for i in range(a, b + 1):
        day = m.days[i]
        date = fmt[i]
        op = src["open"][i]
        mark = src["open" if i == b else "close"][i]
        record_start = len(actions)
        before = cash.sum()
        cash_actions = 0
        for p, j, qty, due, reason in event.pop(i, []):
            if reason == "cash":
                cash[p] += qty
                cash_actions += qty
            elif qty:
                old = books[p].get(j, (0, due))
                books[p][j] = (old[0] + qty, max(old[1], due))
        if i in src["mergers"]:
            j, k, listing, ratio = src["mergers"][i]
            held = [book.get(j, (0, 0))[0] for book in books]
            if sum(held):
                # Ordinary public shares; exchange fractional-entitlement allocation can vary by one share.
                new = allocate(int(math.floor(sum(held) * ratio + 0.5)), held)
                for p, n in enumerate(held):
                    if n:
                        _, due = books[p].pop(j)
                        event[listing].append((p, k, new[p], due, "stock"))
                        actions.append(
                            (day, p, m.symbols[j], "merger", n, new[p], m.days[listing])
                        )
        before_stock = defaultdict(int)
        for book in books:
            for j, (n, _) in book.items():
                before_stock[j] += n
        day_stock_flow = defaultdict(int)
        requested_symbols = defaultdict(float)
        blocked_buy = 0.0
        blocked_sell = 0.0
        legs_by_symbol = defaultdict(list)
        blocked = 0.0
        planned_target = 0.0
        lost_plan = 0.0
        eligible_count = 0
        for p, (arm, ph, h, seat, policy, grid) in enumerate(phases):
            book = books[p]
            active = (i - a) % h == ph and i + h <= b
            expired = {j for j, (n, due) in book.items() if due <= i}
            if not active and not expired:
                continue
            rank = grid[i]
            rank = rank[rank >= 0]
            k = int(seat[i]) if isinstance(seat, np.ndarray) else seat
            selected = []
            if active and k and len(rank):
                if policy == "timing":
                    selected = timing(
                        set(book),
                        rank,
                        k,
                        set(grids["H5"][3][i, :10]),
                        grids["h5_pass"].get(i, set()),
                    )
                else:
                    bound = (
                        int(np.ceil(1.35 * k))
                        if policy == "ridge"
                        else max(k, int(np.ceil(0.15 * len(rank))))
                    )
                    keep = [j for j in rank[:bound] if j in book][:k]
                    selected = (keep + [j for j in rank[:k] if j not in keep])[:k]
            chosen = set(selected)
            vals = {j: n * op[j] for j, (n, due) in book.items()}
            if not all(np.isfinite(list(vals.values()))):
                missing.append(
                    (
                        day,
                        "no_open_mark",
                        str(
                            [
                                m.symbols[j]
                                for j, v in vals.items()
                                if not np.isfinite(v)
                            ]
                        ),
                    )
                )
                break
            # Legacy Rbuf releases expiring lots, reserves sale costs, then applies the buffered targets.
            # The exact-inventory satellite invests against differences from surviving holdings.
            fee_buy = 0.001 if tariff == "lot" else 0.0003
            fee_sell = (
                0.002
                if tariff == "lot"
                else 0.0003 + (0.001 if date < "20230828" else 0.0005)
            )
            available = cash[p] / 100
            free_sales = sum(
                vals[j]
                for j in expired
                if m.planes[3][i, j]
                and (policy in ("ridge", "timing") or j not in chosen)
            )
            locked = sum(
                v for j, v in vals.items() if j not in expired or not m.planes[3][i, j]
            )
            if not chosen:
                target = 0.0
            elif policy in ("ridge", "timing"):
                ok = sum(
                    m.planes[2][i, j]
                    and not (j in book and (j not in expired or not m.planes[3][i, j]))
                    for j in chosen
                )
                share = ok / k
                avail = available + free_sales * (1 - fee_sell)
                target = (
                    min(
                        (avail + locked) / (1 + fee_buy * share),
                        avail / (max(share, 1e-12) * (1 + fee_buy)),
                    )
                    / k
                )
            else:
                equity = available + sum(vals.values())
                target = max(
                    0.0,
                    (
                        equity
                        - sum(
                            v
                            for j, v in vals.items()
                            if j not in chosen
                            and (j not in expired or not m.planes[3][i, j])
                        )
                    )
                    / k,
                )

                def feasible(t):
                    bal = available + free_sales * (1 - fee_sell)
                    for j in chosen:
                        change = t - vals.get(j, 0.0)
                        if change >= 0 and m.planes[2][i, j]:
                            bal -= change * (1 + fee_buy)
                        elif change < 0 and m.planes[3][i, j]:
                            bal -= change * (1 - fee_sell)
                    return bal >= 0

                if not feasible(target):
                    lo = 0.0
                    hi = target
                    for _ in range(22):
                        mid = (lo + hi) / 2
                        if feasible(mid):
                            lo = mid
                        else:
                            hi = mid
                    target = lo
            planned_target += target * len(chosen)
            for j in sorted(expired | chosen):
                old, due = book.get(j, (0, 0))
                value = vals.get(j, 0.0)
                want = target if j in chosen else 0.0
                if (
                    policy in ("ridge", "timing")
                    and old
                    and (j not in expired or not m.planes[3][i, j])
                ):
                    want = value
                diff = want - value
                if j in chosen and old and (policy == "exact" or m.planes[3][i, j]):
                    book[j] = (old, i + h)
                requested_symbols[j] += diff
                if (
                    policy in ("ridge", "timing")
                    and j in chosen
                    and not m.planes[2][i, j]
                    and j in expired
                    and m.planes[3][i, j]
                ):
                    # Legacy kernel liquidates a sellable due lot when its repurchase is blocked.
                    blocked += target
                    blocked_buy += target
                    if detail:
                        orders.append(
                            (
                                day,
                                m.symbols[j],
                                p,
                                target,
                                0,
                                0,
                                0,
                                0,
                                0,
                                0,
                                "blocked_rebuy",
                            )
                        )
                    diff = -value
                    if old:
                        book[j] = (old, due)
                if abs(diff) < 0.000001:
                    continue
                can = m.planes[2 if diff > 0 else 3][i, j] and not susp[i, j]
                if not can or not np.isfinite(op[j]) or op[j] <= 0:
                    blocked += abs(diff)
                    blocked_buy += max(diff, 0)
                    blocked_sell += max(-diff, 0)
                    if detail:
                        orders.append(
                            (day, m.symbols[j], p, diff, 0, 0, 0, 0, 0, 0, "blocked")
                        )
                    continue
                legs_by_symbol[j].append(
                    (p, diff / op[j], i + h if j in chosen else due)
                )
        else:
            # Internal opposing orders settle first. External sells precede buys; shared cash stays attributed by sleeve.
            jobs = []
            external = []
            discard = 0.0
            extplan = 0.0
            turn = 0.0
            commission = stamp = transfer = minimum = trades = 0

            def update(p, j, q, due, expense):
                old, old_due = books[p].get(j, (0, due))
                new = old + q
                assert new >= 0
                if new:
                    books[p][j] = (new, due if q > 0 else old_due)
                else:
                    books[p].pop(j, None)
                cash[p] -= cents(abs(q) * op[j]) * (1 if q >= 0 else -1) + expense

            for j, demands in legs_by_symbol.items():
                buys = [v for v in demands if v[1] > 0]
                sells = [v for v in demands if v[1] < 0]
                pos = sum(v[1] for v in buys)
                neg = -sum(v[1] for v in sells)
                cross = int(min(pos, neg) + 1e-9)
                for batch, sign in [(buys, 1), (sells, -1)]:
                    if not batch:
                        continue
                    req = np.array([abs(v[1]) for v in batch])
                    x = allocate(cross, req)
                    for (p, n, due), qx in zip(batch, x):
                        if qx:
                            update(p, j, sign * qx, due, 0)
                            if detail:
                                allocations.append((day, p, j, sign * qx, 0, 0))
                    if sign * (pos - neg) > 1e-9:
                        residual = np.maximum(0, req - x)
                        jobs.append((sign, j, batch, residual, abs(pos - neg)))
            for sign, j, batch, residual, requested in sorted(
                jobs, key=lambda t: (t[0], t[1])
            ):
                price = op[j]
                planned = requested * price
                extplan += planned
                qty = lot(
                    requested,
                    src["star"][j],
                    sign < 0,
                    sum(book.get(j, (0, 0))[0] for book in books),
                )
                if sign > 0:
                    limits = np.array(
                        [
                            max(0, int(cash[p] // max(1, cents(price))))
                            for p, _, _ in batch
                        ]
                    )
                    qty = lot(min(qty, limits.sum()), src["star"][j])
                else:
                    limits = np.array([books[p].get(j, (0, 0))[0] for p, _, _ in batch])
                while qty > 0:
                    shares = allocate(qty, residual)
                    parts = fees(price * qty, sign > 0, date, tariff)
                    extra = allocate(sum(parts), shares)
                    overs = shares > limits
                    if sign > 0:
                        overs |= np.array(
                            [
                                cash[p] < cents(q * price) + x
                                for (p, _, _), q, x in zip(batch, shares, extra)
                            ]
                        )
                    if not overs.any():
                        break
                    # Cap over-budget entitlements, then distribute available shares to remaining legal demand.
                    limits[overs] = np.maximum(
                        0, np.minimum(limits[overs], shares[overs] - 1)
                    )
                    if np.minimum(limits, shares).sum() < qty:
                        qty = lot(
                            np.minimum(limits, shares).sum(),
                            src["star"][j],
                            sign < 0,
                            before_stock[j],
                        )
                if not qty:
                    shares = np.zeros(len(batch), int)
                    parts = (0, 0, 0)
                    extra = shares
                for (p, n, due), q, expense in zip(batch, shares, extra):
                    if q:
                        update(p, j, sign * q, due, expense)
                        if detail:
                            allocations.append((day, p, j, sign * q, sign * q, expense))
                day_stock_flow[j] += sign * qty
                if sign < 0:
                    assert qty <= before_stock[j]
                total = qty * price
                discard += planned - total
                turn += total
                commission += parts[0]
                stamp += parts[1]
                transfer += parts[2]
                if qty:
                    trades += 1
                    minimum += int(tariff != "lot" and cents(total * 0.0003) < 500)
                if detail:
                    orders.append(
                        (
                            day,
                            m.symbols[j],
                            -1,
                            sign * planned,
                            sign * qty,
                            total,
                            parts[0],
                            parts[1],
                            parts[2],
                            price,
                            "external",
                        )
                    )
            if cash.min() < -1:
                raise ArithmeticError((scope, day, cash.min(), legs, tariff))
            after_stock = defaultdict(int)
            for book in books:
                for j, (n, _) in book.items():
                    after_stock[j] += n
            assert all(
                before_stock[j] + day_stock_flow[j] == after_stock[j]
                for j in set(before_stock) | set(after_stock) | set(day_stock_flow)
            )
            for j, ratio, price_right in src["rights"].get(i, []):
                for p, book in enumerate(books):
                    if j in book:
                        n = book[j][0]
                        actions.append(
                            (
                                day,
                                p,
                                m.symbols[j],
                                "rights_unsubscribed",
                                n,
                                n * ratio,
                                day,
                            )
                        )
            for j, e, pay, listed, dividend, stock in src["record"].get(i, []):
                held = np.array([book.get(j, (0, 0))[0] for book in books])
                if not held.sum():
                    continue
                for p, amount in enumerate(
                    allocate(cents(held.sum() * dividend), held)
                ):
                    if amount:
                        event[pay].append((p, j, amount, 0, "cash"))
                        actions.append(
                            (
                                day,
                                p,
                                m.symbols[j],
                                "cash_cent",
                                held[p],
                                amount,
                                m.days[pay],
                            )
                        )
                for p, qty in enumerate(
                    allocate(int(np.floor(held.sum() * stock + 0.5)), held)
                ):
                    if qty:
                        event[listed].append((p, j, qty, books[p][j][1], "stock"))
                        actions.append(
                            (
                                day,
                                p,
                                m.symbols[j],
                                "bonus",
                                held[p],
                                qty,
                                m.days[listed],
                            )
                        )
            invested = 0.0
            names = set()
            for book in books:
                for j, (n, _) in book.items():
                    invested += n * mark[j]
                    names.add(j)
            claims = 0.0
            for pending in event.values():
                for p, j, n, due, reason in pending:
                    claims += n / 100 if reason == "cash" else n * mark[j]
            # Record-date holders trade cum-dividend until the next ex-date. Do not double count the entitlement on record close.
            claims -= sum(
                float(r[5]) / 100
                if r[3] == "cash_cent"
                else float(r[5]) * mark[m.symbols.get_loc(r[2])]
                for r in actions[record_start:]
                if r[3] in ("cash_cent", "bonus")
            )
            nav = cash.sum() / 100 + invested + claims
            if detail:
                for p, book in enumerate(books):
                    sleeves.append(
                        (
                            day,
                            p,
                            cash[p],
                            sum(n * mark[j] for j, (n, _) in book.items()),
                            len(book),
                        )
                    )
            if not np.isfinite(nav):
                missing.append(
                    (
                        day,
                        "no_close_mark",
                        " ".join(
                            m.symbols[j] for j in names if not np.isfinite(mark[j])
                        ),
                    )
                )
                break
            external_flow_cash = cash.sum() - before - cash_actions
            if detail:
                # The per-symbol external journal reconciles independently with attributed cash in cents.
                flow_sum = (
                    sum(
                        cents(abs(r[4]) * r[9]) * (1 if r[4] > 0 else -1)
                        + r[6]
                        + r[7]
                        + r[8]
                        for r in reversed(orders[-(len(jobs) or 0) :])
                        if r[0] == day and r[-1] == "external"
                    )
                    if jobs
                    else 0
                )
                assert abs(float(external_flow_cash + flow_sum)) <= 1.00001, (
                    day,
                    external_flow_cash,
                    flow_sum,
                )
            daily.append(
                (
                    day,
                    nav,
                    cash.sum() / 100,
                    invested,
                    claims,
                    len(names),
                    planned_target,
                    extplan,
                    turn,
                    discard,
                    blocked,
                    commission / 100,
                    stamp / 100,
                    transfer / 100,
                    minimum,
                    trades,
                    sum(abs(v) for v in requested_symbols.values()),
                    sum(max(v, 0) for v in requested_symbols.values()),
                    blocked_buy,
                    blocked_sell,
                )
            )
            previous = nav
            continue
        break
    cols = "date nav cash equity claims positions target legal_plan filled discarded blocked commission stamp transfer min_triggers trades planned_external planned_external_buy blocked_buy blocked_sell".split()
    return (
        pd.DataFrame(daily, columns=cols),
        pd.DataFrame(
            orders,
            columns="date instrument phase signed_plan signed_shares value commission_cent stamp_cent transfer_cent price status".split(),
        ),
        pd.DataFrame(
            actions,
            columns="date phase instrument event holder_shares entitlement settle".split(),
        ),
        missing,
        pd.DataFrame(sleeves, columns="date phase cash_cent equity stocks".split()),
        pd.DataFrame(
            allocations, columns="date phase stock shares external fee_cent".split()
        ),
    )


def main(group):
    m = book43.book(False)
    src = matrices(m)
    r = book43.frozen(False)
    f = r.merge(pd.read_parquet(RESULT / "scores_h5.parquet"), validate="1:1")
    rank = (
        f.groupby("entry_idx")[["R", "score"]]
        .rank()
        .div(f.groupby("entry_idx").R.transform("size") + 1, axis=0)
    )
    rr, k, _ = book43.pack(m, r, r.R)
    hh = target_grid(m, f, "score", "Pool")[0]
    blend = book43.pack(m, f, 0.7 * rank.R + 0.3 * rank.score)
    grids = {
        "Rbuf": (10, k, "ridge", rr),
        "H5": (5, 10, "exact", hh),
        "blend": (10, blend[1], "ridge", blend[0]),
        "timing": (10, k, "timing", rr),
        "h5_pass": {
            e: set(m.symbols.get_indexer(v.instrument))
            for e, v in f[rank.score >= 0.5].groupby("entry_idx")
        },
    }
    for h in (5, 10):
        for seats in (10, 30):
            grids[f"B3_{h}_{seats}"] = (h, seats, "exact", hh)
    accounts = (
        {"Rbuf": [("Rbuf", 1.0)], "mix": [("Rbuf", 0.7), ("H5", 0.3)]}
        if group == "main"
        else (
            {
                key: [(key, 1.0)]
                for key in [
                    "blend",
                    "timing",
                    "B3_5_10",
                    "B3_10_10",
                    "B3_5_30",
                    "B3_10_30",
                ]
            }
            if group == "models"
            else {"separate_R": [("Rbuf", 1.0)], "separate_H": [("H5", 1.0)]}
        )
    )
    for acc, legs in accounts.items():
        for cap in [2_000_000, 5_000_000, 20_000_000]:
            capital = round(
                cap * ({"separate_R": 0.7, "separate_H": 0.3}.get(acc, 1.0))
            )
            for tariff in ["full", "min", "lot"] if group == "main" else ["full"]:
                all_d = []
                all_t = []
                all_a = []
                errors = []
                all_s = []
                all_alloc = []
                for scope, st, en in windows(m):
                    keep = scope.startswith("seg") and tariff == "full"
                    d, t, ac, err, sl, alloc = trade(
                        m, src, grids, scope, st, en, capital, legs, tariff, keep
                    )
                    all_s.append(sl.assign(scope=scope))
                    all_alloc.append(alloc.assign(scope=scope))
                    all_d.append(d.assign(scope=scope))
                    all_t.append(t.assign(scope=scope))
                    all_a.append(ac.assign(scope=scope))
                    errors.extend((scope, *z) for z in err)
                dst = f"E2a/{acc}/{cap}/{tariff}"
                save(dst + "/daily.parquet", pd.concat(all_d))
                save(dst + "/actions.parquet", pd.concat(all_a))
                if tariff == "full":
                    save(dst + "/orders.parquet", pd.concat(all_t))
                    save(dst + "/sleeves.parquet", pd.concat(all_s))
                    save(dst + "/allocations.parquet", pd.concat(all_alloc))
                save(
                    dst + "/endpoints.csv",
                    pd.DataFrame(
                        errors, columns=["scope", "first_unvalued", "reason", "symbols"]
                    ),
                )
                print(acc, cap, tariff, len(errors), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])

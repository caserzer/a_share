"""Frozen-close selections, EP48 open intentions and EP49 single-broker settlement."""

from collections import defaultdict
from dataclasses import replace
from functools import partial
from types import FunctionType
import numpy as np
from inputs49 import parent, contract as c
import broker47
import orders48


def commission_parts(value, date, buy, rate):
    if value <= 0:
        return (0.0, 0.0, 0.0)
    _, transfer, stamp = broker47.charges(value, date, buy)
    return max(5.0, np.floor(value * rate * 100 + 0.500000001) / 100), transfer, stamp


def open_clear(rate):
    if rate == 0.0003:
        return parent.clear

    # Reuse the original allocation and feedback loops with only the tariff replaced.
    def bind(fn, **kwargs):
        return FunctionType(
            fn.__code__,
            dict(fn.__globals__, **kwargs),
            fn.__name__,
            fn.__defaults__,
            fn.__closure__,
        )

    split = bind(broker47.split_order, charges=partial(commission_parts, rate=rate))
    clear = bind(orders48.clear, split_order=split)
    clear.__kwdefaults__ = orders48.clear.__kwdefaults__
    return clear


def legs(arch):
    return {
        "C2": [(10, 2, 15, 0.7), (5, 1, 10, 0.3)],
        "C5": [(10, 5, 15, 0.7), (5, 5, 6, 0.3)],
        "B": [(10, 2, 22, 1.0)],
        "M2": [(10, 10, 0, 0.7), (5, 5, 10, 0.3)],
    }[arch]


def rotation(arch, phase, i, a, b):
    result = {}
    offset = 0
    for h, s, k, weight in legs(arch):
        active = c.active_sleeve_for_session(
            i, a, b, hold_sessions=h, sleeves=s, phase_offset=phase % (h // s)
        )
        if active is not None:
            result[offset + active] = (h, k)
        offset += s
    return result


def close_choices(arch, sub, active, g, pos, equity, close, star, cap_mult, rate, date):
    choices, skipped = {}, []
    if g is None:
        return choices, skipped
    prices = {
        j: round(close[j] * 100) for j in g.r if np.isfinite(close[j]) and close[j] > 0
    }
    for p, (h, k) in active.items():
        held = set(np.flatnonzero(pos[p]))
        if arch == "M2":
            chosen, _, k = parent.choose("M2_liq", h, g, held)
            choices[p] = (h, k, [(j, (g.q if h == 5 else g.r)[j]) for j in chosen])
            continue
        if arch in ("C2", "C5"):
            ranks, order = (g.q, g.alpha) if h == 5 else (g.r, g.ridge)
            bound = max(k, (15 * len(g.r) + 99) // 100) if h == 5 else 21
            eligible = g.liq if h == 5 else dict.fromkeys(g.r, True)
            selected, rejected = c.select_buffered_with_affordable_sub(
                order,
                held_in_sleeve=held,
                seats_k=k,
                keep_bound=bound,
                eligible_mask=eligible,
                close_price_cents=prices,
                star_mask=dict(enumerate(star)),
                sleeve_close_equity_cents=round(equity[p] * 100),
                trade_date=date,
                enable_sub=sub,
                cap_multiple=cap_mult,
                buy_fee_fn=partial(c.default_buy_fee_cents, commission_rate=rate),
            )
            for j in rejected:
                if j not in prices:
                    raise parent.Gap(f"missing close for ranked candidate {j}")
                value = prices[j] * (200 if star[j] else 100)
                skipped.append(
                    (
                        p,
                        j,
                        ranks[j],
                        value / 100,
                        cap_mult * round(equity[p] * 100) / k / 100,
                    )
                )
            choices[p] = (h, k, [(j, ranks[j]) for j in selected])
            continue

        def select(candidates, eligible, bound, seats, rank):
            # The affordability cap uses the entire sleeve K, including carve-out seats.
            limit = int(np.floor(cap_mult * equity[p] * 100 / k + 1e-9))
            keep = [j for j in candidates[:bound] if j in held and eligible(j)][:seats]
            names = list(keep)
            for j in candidates:
                if len(names) >= seats:
                    break
                if j in names or not eligible(j):
                    continue
                if sub and j not in held:
                    if j not in prices:
                        raise parent.Gap(f"missing close for ranked candidate {j}")
                    value = (200 if star[j] else 100) * prices[j]
                    if (
                        value
                        + c.default_buy_fee_cents(value, date, commission_rate=rate)
                        > limit
                    ):
                        skipped.append((p, j, rank[j], value / 100, limit / 100))
                        continue
                names.append(j)
            return [(j, rank[j]) for j in names]

        if arch == "B":
            bound = max(10, (15 * len(g.r) + 99) // 100)
            alpha = select(
                g.alpha,
                lambda j: g.liq[j]
                and (g.q[j] <= 10 or (j in held and g.q[j] <= bound and g.r[j] > 30)),
                bound,
                7,
                g.q,
            )
            used = {j for j, _ in alpha}
            names = alpha + select(
                g.ridge, lambda j: j not in used, 30, k - len(alpha), g.r
            )
        else:
            raise ValueError(f"Unknown architecture {arch}")
        choices[p] = (h, k, names)
    return choices, skipped


def targets(choices, pos, due, i, cash, claims, pending, px, buy, sell, date, rate):
    """Parent ideal denominator and funded open intention for the specified active sleeves."""
    n = len(cash)
    plan, intent = (defaultdict(lambda: np.zeros(n)) for _ in range(2))
    goals = {}
    expired = (pos > 0) & (due <= i)
    for p, j in zip(*np.where(expired)):
        plan[j][p] = intent[j][p] = -pos[p, j]
    buyvar = rate + (0.00002 if date < "2022-04-29" else 0.00001)
    sellvar = buyvar + (0.001 if date < "2023-08-28" else 0.0005)
    clean = np.nan_to_num(px)
    for p, (h, k, names) in choices.items():
        ids = [j for j, _ in names]
        value = pos[p] * clean
        wealth = cash[p] + value.sum() + (pending[p] * clean).sum() + claims[p]
        locked = (pos[p] > 0) & (~expired[p] | ~sell)
        share = sum(buy[j] and not locked[j] for j in ids) / k
        free = cash[p] + value[expired[p] & sell].sum() * (1 - sellvar)
        funded = (
            min(
                (free + value[locked].sum()) / (1 + buyvar * share),
                free / (max(share, 1e-12) * (1 + buyvar)),
            )
            / k
        )
        if h == 5:
            other = set(np.flatnonzero(pos[p])) - set(ids)
            sales = sum(value[j] for j in other if expired[p, j] and sell[j])
            unavailable = sum(
                value[j] for j in other if not expired[p, j] or not sell[j]
            )
            funded = max(0, (cash[p] + value.sum() - unavailable) / k)

            def affordable(target):
                balance = cash[p] + sales * (1 - sellvar)
                for j in ids:
                    diff = target - value[j]
                    if diff > 0 and buy[j]:
                        balance -= diff * (1 + buyvar)
                    if diff < 0 and sell[j]:
                        balance -= diff * (1 - sellvar)
                return balance >= 0

            if not affordable(funded):
                lo, hi = 0.0, funded
                for _ in range(22):
                    mid = (lo + hi) / 2
                    if affordable(mid):
                        lo = mid
                    else:
                        hi = mid
                funded = lo
        for j, rank in names:
            if not np.isfinite(px[j]) or px[j] <= 0:
                raise parent.Gap(f"unpriced seat {p}/{j}")
            goals[p, j] = (i + h, wealth / k, rank, k)
            plan[j][p] = wealth / k / px[j] - pos[p, j]
            intent[j][p] = 0.0 if locked[j] and h != 5 else funded / px[j] - pos[p, j]
    return plan, intent, goals


def holdings(pos):
    return {(p, j): int(pos[p, j]) for p, j in zip(*np.nonzero(pos))}


def cents(values):
    # Dividend entitlements can carry fractional cents. Only settled whole cents fund buys.
    return np.floor(values * 100 + 1e-7).astype("int64")


def freeze(m, cash, pos, close, goals, demands, signal, date, mult, rate, full):
    prices = {j: round(close[j] * 100) for j in demands if np.isfinite(close[j])}
    args = dict(
        base_demands={
            (p, j): v[p] for j, v in demands.items() for p in np.flatnonzero(v)
        },
        close_holdings=holdings(pos),
        settled_cash_cents=cents(cash),
        close_price_cents=prices,
        star_mask=m.star_map,
        instrument_code=m.symbols,
        signal_date=signal,
        trade_date=date,
        commission_rate=rate,
    )
    base = c.freeze_close_orders(**args)
    if not full:
        return base, base
    seats = [
        c.TopupSeat(
            p,
            j,
            int(rank),
            round(ideal * 100),
            int(np.floor(ideal * mult * 100 + 1e-8)),
        )
        for (p, j), (_, ideal, rank, _) in goals.items()
    ]
    return base, c.freeze_close_orders(**args, topup_seats=seats)


def settle(m, i, book, cash, pos):
    # A conversion voids the old ticket before matching. The delisted predecessor
    # can lack an opening quote even when the listed successor is fully valued.
    book = replace(
        book,
        orders=tuple(
            o for o in book.orders if tuple(pos[:, o.security]) == o.closing_inventory
        ),
    )
    ids = [o.security for o in book.orders]
    known = {j: round(m.op[i, j] * 100) for j in ids if np.isfinite(m.op[i, j])}
    if len(known) != len(ids):
        raise parent.Gap("unpriced frozen auction")
    return c.settle_frozen_open(
        book,
        opening_cash_cents=cents(cash),
        opening_holdings=holdings(pos),
        open_price_cents=known,
        can_buy={j: m.buy[i, j] for j in ids},
        can_sell={j: m.sell[i, j] for j in ids},
        auction_date=book.trade_date,
    )

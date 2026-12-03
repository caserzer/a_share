"""D3 uses raw carried custody marks; EP50's order and fee interface remains in integer cents."""

from dataclasses import replace
import numpy as np
from engine51 import band, fc


def marked_stock(marks, hold, pending):
    total = 0.0
    for balance in (hold, pending):
        for (_, j), qty in balance.items():
            if qty:
                value = marks[j]
                if not np.isfinite(value) or value <= 0:
                    raise ValueError(f"Missing closing custody mark for security {j}")
                total += qty * value
    return total


def select(native, cash, hold, pending, closes, marks, star, limit, retained):
    ids = (
        {j for _, j in hold}
        | {j for _, j in pending}
        | {o.security for o in native.orders}
    )
    if all(abs(marks[j] * 100 - closes[j]) < 1e-8 for j in ids):
        return band.freeze_capped_proxy_buys(
            native,
            cash,
            post_sell_holdings=hold,
            pending_holdings=pending,
            close_cents=closes,
            limit_cents=limit,
            star_mask=star,
        )
    broker = fc._v1()

    def values(orders):
        stock = retained + sum(
            sum(o.external_by_sleeve) * marks[o.security] for o in orders
        )
        protected = sum(sum(o.external_by_sleeve) * o.buy_limit_cents for o in orders)
        return round(stock * 100), protected

    native_value, eligible = values(native.orders)

    def result(orders, pct, stock, protected):
        return orders, band.CapDecision(
            pct, limit, native_value, stock, eligible, protected
        )

    if native_value <= limit:
        return result(native, 100, native_value, eligible)
    retained_cents = round(retained * 100)
    if retained_cents > limit:
        return result(
            replace(native, orders=(), reserved_cents=(0,) * len(cash)),
            0,
            retained_cents,
            0,
        )
    for pct in range(99, -1, -1):
        orders = []
        reserves = [0] * len(cash)
        for order in native.orders:
            q = order.external_by_sleeve
            qty = broker._legal_buy_shares(sum(q) * pct // 100, star[order.security])
            if qty:
                allocation = tuple(broker._allocate(qty, q))
                orders.append(replace(order, external_by_sleeve=allocation))
                cost = broker._buy_order_reserve(
                    allocation,
                    order.buy_limit_cents,
                    native.trade_date,
                    native.commission_rate,
                )
                reserves = [a + b for a, b in zip(reserves, cost, strict=True)]
        stock, protected = values(orders)
        if (
            stock <= limit
            and protected <= limit - retained_cents
            and all(r <= c for r, c in zip(reserves, cash, strict=True))
        ):
            return result(
                replace(native, orders=tuple(orders), reserved_cents=tuple(reserves)),
                pct,
                stock,
                protected,
            )
    raise ArithmeticError(
        "Zero buys must be fundable when retained inventory meets limit"
    )

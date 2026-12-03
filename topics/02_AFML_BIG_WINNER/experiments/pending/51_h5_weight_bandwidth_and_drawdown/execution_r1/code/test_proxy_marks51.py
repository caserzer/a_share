"""Exercise non-cent suspended marks at the D3 freeze boundary."""

import numpy as np
from engine51 import fc
from proxy_marks51 import marked_stock, select


def sample():
    v = fc._v1()
    orders = v.Step2FrozenBuys(
        "2021-02-01",
        0.0003,
        (v.Step2BuyOrder(1, 101, (100,)),),
        (10600,),
        {1: 100},
        {1: 100},
    )
    return orders, {(0, 0): 100}, {0: 1123, 1: 100}, np.array([11.2344, 1.0])


def test_fractional_retained_inventory_uses_fund_level_rounding():
    o, h, c, m = sample()
    stock = marked_stock(m, h, {})
    result, d = select(o, (50000,), h, {}, c, m, {0: False, 1: False}, 122300, stock)
    assert (
        d.native_stock_cents == 122344
        and not result.orders
        and d.selected_stock_cents == 112344
    )
    assert d.scale_pct == 99 and d.passive_excess_cents == 0
    result, d = select(o, (50000,), h, {}, c, m, {0: False, 1: False}, 112330, stock)
    assert d.scale_pct == 0 and not result.orders and d.passive_excess_cents == 14


def test_original_orders_survive_nonbinding_raw_mark_cap():
    o, h, c, m = sample()
    result, d = select(
        o, (50000,), h, {}, c, m, {0: False, 1: False}, 122344, marked_stock(m, h, {})
    )
    assert result is o and d.scale_pct == 100 and d.unused_cents == 0

"""Independent reconstruction from dated sleeve events, with actual initial budgets."""

import numpy as np
from audit50 import err


def audit(book, f):
    daily = f["daily"].set_index("i", verify_integrity=True)
    pair = ["i", "p"]
    triple = pair + ["j"]
    s = f["sleeves"].set_index(pair, verify_integrity=True)
    t = f["custody"]
    custody = t.set_index(triple, verify_integrity=True)
    prev = t[t.i < book.b].assign(i=lambda x: x.i + 1).set_index(triple)
    acts, flows, trans = f["actions"], f["flows"], f["transfers"]

    def act(kind, keys):
        return acts[acts.kind.eq(kind)].groupby(keys).value.sum().astype(float)

    listed = prev.shares.add(flows.groupby(triple).shares.sum(), fill_value=0)
    for kind in ("listed", "conversion_in", "conversion_out"):
        listed = listed.add(act(kind, triple), fill_value=0)
    pending = prev.pending.add(act("share_entitlement", triple), fill_value=0).subtract(
        act("listed", triple), fill_value=0
    )
    share = max(err(listed, custody.shares), err(pending, custody.pending))
    paid = act("payment", pair).reindex(s.index, fill_value=0)
    spent = (
        flows.assign(amount=flows.shares * flows.price + flows.fee)
        .groupby(pair)
        .amount.sum()
    )
    transfer = (
        trans.assign(
            amount=np.where(trans.event == "released", 1, -1) * trans.cents / 100
        )
        .groupby(pair)
        .amount.sum()
        .astype(float)
    )
    cash = (
        paid.add(transfer, fill_value=0)
        .sub(spent, fill_value=0)
        .reindex(s.index, fill_value=0)
        .groupby(level="p")
        .cumsum()
        + book.initial[s.index.get_level_values("p")]
    )
    claims = (
        (act("entitlement", pair).reindex(s.index, fill_value=0) - paid)
        .groupby(level="p")
        .cumsum()
    )
    mark = np.where(t.i == book.b, book.m.op[t.i, t.j], book.m.cl[t.i, t.j])
    stock = t.assign(value=(t.shares + t.pending) * mark).groupby(pair).value.sum()
    fees = flows.groupby(["i", "clock", "j"]).fee.sum()
    orders = f["orders"].set_index(["i", "clock", "j"], verify_integrity=True)
    share = max(
        share, err(flows.groupby(["i", "clock", "j"]).shares.sum(), orders.external)
    )
    errors = dict(
        shares=share,
        cash=max(
            err(cash, s.cash),
            err(
                (s.cash + s.earmark).groupby(level="i").sum() + book.reserve, daily.cash
            ),
        ),
        claims=err(claims, s.receivable),
        stock=err(stock, s.stock_value),
        fees=err(fees, orders.fee),
        nav=err(daily.cash + daily.stock_value + daily.receivable, daily.nav),
    )
    assert (
        len(daily) == 1391
        and len(s) == 1391 * len(book.cash)
        and errors["shares"] == 0
        and max(errors.values()) < 0.005
    ), errors
    return errors

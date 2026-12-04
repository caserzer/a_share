from collections import defaultdict
from shared53 import CFG, OUT, ROOT, csv, external_buy_lot_cny
import numpy as np
import pandas as pd
from parents import st
from broker47 import lots


def run(cap):
    st.CAP = cap
    ref = pd.read_parquet(
        ROOT / CFG["sources"]["parent_5m" if cap == 5_000_000 else "parent_20m"]
    )
    a, b = int(ref.i.min()), int(ref.i.max())
    book = st.Ledger("M2_liq", a, b)
    native_plan, native_clear = st.parent.plan_open, st.parent.clear
    orders = []
    seats = []
    daily = []
    positions = []
    tickets = []
    inventory_days = []

    def plan(*args, **kwargs):
        nonlocal planned, intents, goals
        planned, intents, goals, unpriced = native_plan(*args, **kwargs)
        held = (book.pos + book.pending) > 0
        without_buy = held.copy()
        for j, values in planned.items():
            without_buy[:, j] &= values <= 0
        opening = st.m.op[i]
        inventory_days.append(
            dict(
                i=i,
                date=st.parent.DAYS[i],
                held_seats=held.sum(),
                no_buy_demand_seats=without_buy.sum(),
                no_buy_demand_inventory_cny=np.nansum(
                    np.where(without_buy, book.pos + book.pending, 0) * opening
                ),
                cash_before=book.cash.sum(),
                dividend_receivable=book.claims.sum(),
                unpriced_seats=len(unpriced),
                unpriced_nominal=sum(x[2] for x in unpriced),
            )
        )
        for (p, j), (_, _, _, nominal, budget) in goals.items():
            group = st.groups[i]
            seats.append(
                (
                    i,
                    p,
                    j,
                    st.m.symbols[j],
                    (group.r if p < 10 else group.q)[j],
                    nominal,
                    budget,
                    book.cash[p],
                    st.m.op[i, j],
                    book.pos[p, j],
                    intents.get(j, np.zeros(15))[p],
                )
            )
        return planned, intents, goals, unpriced

    def clear(*args, **kwargs):
        after, fills, adjusted = native_clear(*args, **kwargs)
        for j in set(planned) | set(adjusted):
            price = st.m.op[i, j]
            v = adjusted.get(j, np.zeros(15))
            buy = np.maximum(v, 0) * st.m.buy[i, j]
            sell = np.maximum(-v, 0) * st.m.sell[i, j]
            net = buy.sum() - sell.sum()
            legal = lots(net, book.pos[:, j].sum(), st.m.star[j])
            loss = (
                external_buy_lot_cny(buy.sum(), sell.sum(), legal, price)
                if np.isfinite(price) and price > 0
                else np.nan
            )
            flow, ext, fees, pfees = fills.get(j, (np.zeros(15), np.zeros(15), [], []))
            demand = np.maximum(planned.get(j, np.zeros(15)), 0)
            # Matched internal buys precede residual external demand in the broker.
            crossed = np.maximum(flow - ext, 0)
            weights = np.maximum(buy - crossed, 0)
            wanted = np.maximum(intents.get(j, np.zeros(15)), 0)
            permitted = wanted * st.m.buy[i, j]
            plan_value = demand.sum() * price
            observed_buy = flow.clip(min=0).sum() * price
            blocked = (wanted.sum() - permitted.sum()) * price
            budget = (demand.sum() - wanted.sum()) * price
            feedback = (permitted.sum() - buy.sum()) * price
            other = plan_value - observed_buy - loss
            tickets.append(
                (
                    i,
                    j,
                    st.m.symbols[j],
                    price,
                    buy.sum(),
                    sell.sum(),
                    net,
                    legal,
                    ext.sum(),
                    crossed.sum(),
                    plan_value,
                    observed_buy,
                    loss,
                    budget,
                    blocked,
                    feedback,
                    other - budget - blocked - feedback,
                    other,
                    book.pos[:, j].sum(),
                    np.sum(fees),
                )
            )
            for p in np.flatnonzero(demand + np.abs(v) + np.abs(flow)):
                fragment = (
                    loss * weights[p] / weights.sum() if weights.sum() > 0 else 0.0
                )
                orders.append(
                    (
                        i,
                        j,
                        p,
                        price,
                        demand[p],
                        buy[p],
                        sell[p],
                        crossed[p],
                        ext[p],
                        flow[p],
                        fragment,
                        loss,
                    )
                )
        return after, fills, adjusted

    st.parent.plan_open, st.parent.clear = plan, clear
    try:
        for i in range(a, b + 1):
            planned = intents = goals = None
            row, _ = book.step(i, policy="drift")
            daily.append(row)
            if cap == 5000000:
                for p, j in zip(*np.where(book.pos + book.pending > 0)):
                    positions.append(
                        (i, p, j, int(book.pos[p, j]), int(book.pending[p, j]))
                    )
    finally:
        st.parent.plan_open, st.parent.clear = native_plan, native_clear
    frame = pd.DataFrame(daily)
    for k in ["nav", "cash", "stock_value", "receivable", "fee"]:
        np.testing.assert_array_equal((frame[k] * 100).round(), (ref[k] * 100).round())
    if positions:
        orig = pd.read_parquet(
            (ROOT / CFG["sources"]["parent_5m"]).with_name(
                "M2_liq_5000000_drift_positions.parquet"
            )
        )
        np.testing.assert_array_equal(orig.to_numpy(), np.array(positions))
    order = pd.DataFrame(
        orders,
        columns="i j sleeve price planned_buy eligible_buy eligible_sell internal_buy external_filled sleeve_flow allocated_lot_cny order_lot_cny".split(),
    )
    order["other_unbought_cny"] = (
        order.planned_buy - order.sleeve_flow.clip(lower=0)
    ) * order.price - order.allocated_lot_cny
    order.to_parquet(OUT / f"parent_{cap}_orders.parquet", index=False)
    pd.DataFrame(
        seats,
        columns="i sleeve j instrument rank nominal_budget funded_budget available_cash raw_price held intended".split(),
    ).to_parquet(OUT / f"parent_{cap}_seats.parquet", index=False)
    pd.DataFrame(inventory_days).merge(
        ref[["i", "fee", "cash", "receivable", "nav"]], on="i", validate="1:1"
    ).to_parquet(
        OUT / f"parent_{cap}_inventory.parquet", index=False, compression="zstd"
    )
    tickets = pd.DataFrame(
        tickets,
        columns="i j instrument raw_price eligible_buy eligible_sell net_quantity legal_submitted external_filled internal_cross planned_buy_cny actual_buy_cny lot_cny plan_to_funded_cny direction_blocked_cny cash_feedback_cny residual_cny other_cny preheld_shares actual_fee".split(),
    )
    assert not tickets.duplicated(["i", "j"]).any()
    np.testing.assert_array_equal(tickets.legal_submitted, tickets.external_filled)
    tickets["date"] = tickets.i.map(ref.set_index("i").date)
    tickets.to_parquet(
        OUT / f"parent_{cap}_external.parquet", index=False, compression="zstd"
    )
    lag = (ref.stock_value / ref.nav).shift(1, fill_value=0)
    rows = []
    for label, mask in [
        ("common", ref.date.between("2021-02-19", "2022-04-26")),
        ("2026_safe", ref.date.between("2026-01-01", "2026-09-18")),
    ] + [
        (str(y), ref.date.str.startswith(str(y)) & ref.i.lt(b))
        for y in range(2021, 2027)
    ]:
        g = order[order.i.isin(ref.i[mask])]
        loss = g.groupby(["i", "j"]).order_lot_cny.first().groupby("i").sum()
        np.testing.assert_allclose(loss.sum(), g.allocated_lot_cny.sum(), atol=0.01)
        t = tickets[tickets.i.isin(ref.i[mask])]
        missing = t.planned_buy_cny.sum() - t.actual_buy_cny.sum()
        path = ref.nav[mask]
        rows.append(
            dict(
                net_unbought_cny=missing,
                lot_fraction_signed=loss.sum() / missing if missing else np.nan,
                within_window_mdd=(1 - path / path.cummax()).max(),
                end_cash=ref.cash[mask].iloc[-1],
                end_receivable=ref.receivable[mask].iloc[-1],
                fees=ref.fee[mask].sum(),
                capital=cap,
                period=label,
                mean_lag_cap=lag[mask].mean(),
                lot_cny=loss.sum(),
                other_net_shortfall=g.other_unbought_cny.sum(),
                mean_daily_lot_to_nav=(
                    loss.reindex(ref.i[mask], fill_value=0).to_numpy() / ref.nav[mask]
                ).mean(),
                unknown_price_rows=g.price.isna().sum(),
            )
        )
    return rows


if __name__ == "__main__":
    st.m = st.parent.Market("300")
    st.groups = st.parent.frames(st.m)
    st.records = defaultdict(set)
    last = {}
    for i, acts in st.m.actions.items():
        for j, r, *_ in acts:
            st.records[r].add(j)
            last[r, j] = max(i, last.get((r, j), -1))
    st.expire = defaultdict(list)
    for key, day in last.items():
        st.expire[day].append(key)
    csv("parent_scale", run(5000000) + run(20000000))
    sides = []
    for cap in [5000000, 20000000]:
        g = pd.read_parquet(OUT / f"parent_{cap}_seats.parquet")
        g["retained"] = g.held > 0
        g["no_raw_quote"] = ~np.isfinite(g.raw_price) | (g.raw_price <= 0)
        sides.append(g.drop(columns="j"))
    pair = sides[0].merge(
        sides[1],
        on=["i", "sleeve", "instrument"],
        how="outer",
        indicator=True,
        suffixes=("_5m", "_20m"),
        validate="1:1",
    )
    pair["date"] = st.parent.DAYS[pair.i]
    pair["leg"] = np.where(pair.sleeve < 10, "ridge", "h5")
    pair.to_parquet(
        OUT / "parent_paired_seats.parquet", index=False, compression="zstd"
    )

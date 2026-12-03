"""Verify per-sleeve holdings, cash, order clocks, cash reservations and earmark ownership."""

import json
import multiprocessing as mp
from runtime50f import (
    OUT,
    ROOT,
    CAP,
    matrix,
    bookpath,
    oldpath,
    read_book,
    load_market,
    parent,
    np,
    pd,
    save,
    issue_event,
)
import audit50
from followup_contract import (
    CorridorTransferState,
    evaluate_corridor_close,
    withhold_and_split_tranche,
    release_earmark_at_rotation,
)


def audit_pool_plan(task, plan, terminal_i):
    clock = task[0]
    price = market.op if clock == "raw_open" else market.cl
    last = terminal_i if clock == "raw_open" else terminal_i - 1
    keys = ["i", "p", "j"]
    pos = read_book(task, "custody")
    flows = read_book(task, "flows")
    selected = read_book(task, "selections").set_index(keys, verify_integrity=True)
    sleeves = read_book(task, "sleeves").set_index(["i", "p"], verify_integrity=True)
    pos["stock_at_clock"] = (pos.shares + pos.pending) * price[pos.i, pos.j]
    nav = sleeves.cash + sleeves.receivable
    nav = nav.add(pos.groupby(["i", "p"]).stock_at_clock.sum(), fill_value=0)
    nav = nav.add(flows.groupby(["i", "p"]).fee.sum(), fill_value=0).rename("equity")
    # Reverse the same-clock fills. Pooled fills exchange cash and stock at one price.
    inventory = pos.set_index(keys).shares.subtract(
        flows.groupby(keys).shares.sum(), fill_value=0
    )
    seats = (
        selected.join(nav, on=["i", "p"]).join(inventory.rename("before")).reset_index()
    )
    seats = seats.loc[seats.i <= last].copy()
    px = price[seats.i, seats.j]
    seats["quantity"] = (
        seats.equity / np.where(seats.h.eq(10), 15, 6) / px - seats.before.fillna(0)
    ).clip(lower=0)
    prev = pos.assign(i=pos.i + 1)
    obligations = prev.loc[
        prev.i.le(last) & prev.shares.gt(0) & prev.due.le(prev.i)
    ].set_index(keys)
    obligations = obligations.loc[~obligations.index.isin(selected.index)].reset_index()
    for side, expected, reference in (
        ("buy", seats.groupby(["i", "j"]).quantity.sum(), price),
        ("sell", obligations.groupby(["i", "j"]).shares.sum(), market.cl),
    ):
        actual = plan.loc[plan.side.eq(side)].set_index(
            ["i", "j"], verify_integrity=True
        )
        gap = actual.plan.subtract(expected, fill_value=0)
        assert gap.abs().max() < 1e-7, (task, side, gap.abs().nlargest())
        i, j = (actual.index.get_level_values(k).to_numpy() for k in ("i", "j"))
        np.testing.assert_allclose(
            actual.reference, reference[i - int(side == "sell"), j], rtol=0, atol=1e-9
        )


def audit_clock(task):
    clock, mode, phase, tariff = task
    path = bookpath(task)
    meta = json.loads((path / "source.json").read_text())
    location = ROOT / meta["sealed_source"] if meta["reused"] else path
    audit50.directory = lambda _: location
    row = audit50.audit((CAP, "C5_scaled_nosub", clock, phase, 0, mode))
    row.update(mode=mode, tariff=tariff, reused=meta["reused"])
    b = read_book(task, "budgets")
    orders = read_book(task, "orders")
    daily = read_book(task, "daily").set_index("i")
    plan_rows = read_book(task, "original_plan") if clock.startswith("raw") else orders
    if clock.startswith("raw"):
        audit_pool_plan(task, plan_rows, daily.index.max())
        assert not plan_rows.duplicated(["i", "side", "j"]).any()
        np.testing.assert_allclose(
            plan_rows.filled,
            np.minimum(plan_rows.plan, plan_rows.eligible_filled_shares),
            rtol=0,
            atol=1e-9,
        )
    sums = (
        plan_rows.assign(
            pn=plan_rows.plan * plan_rows.reference,
            fn=plan_rows.filled * plan_rows.reference,
        )
        .groupby("i")[["pn", "fn"]]
        .sum()
        .reindex(daily.index, fill_value=0)
    )
    np.testing.assert_allclose(sums, daily[["plan", "matched"]], rtol=0, atol=0.005)
    if clock.startswith("C_2step"):
        assert (orders.filled >= 0).all() and (
            orders.filled <= orders.plan + 1e-8
        ).all()
        assert not orders.i.eq(daily.index.max()).any()
        assert set(orders.clock) <= {"sell_close", "buy_close"}
        budget = (
            b.before_budget_cents if clock.endswith("strict") else b.confirmed_cents
        )
        assert (
            (b.freeze_i == b.i).all()
            and (b.budget_cents == budget).all()
            and (b.reserved_cents <= budget).all()
        )
        buys = orders.loc[orders.clock.eq("buy_close") & orders.submitted.gt(0)].copy()
        i, j = buys.i.to_numpy(int), buys.j.to_numpy(int)
        ref = np.rint(
            (market.op if clock.endswith("strict") else market.cl)[i, j] * 100
        ).astype(int)
        np.testing.assert_array_equal(np.rint(buys.reference * 100), ref)
        lim = np.minimum(
            np.rint(market.up[i, j] * 100),
            (ref * (105 if clock.endswith("strict") else 101) + 50) // 100,
        )
        np.testing.assert_array_equal(buys.limit_cents, lim)
        normal = (
            (market.buy[i, j] | market.sell[i, j])
            & np.isfinite(observed[i, j])
            & (observed[i, j] > 0)
        )
        close = np.rint(market.cl[i, j] * 100)
        allowed = normal & (close < np.rint(market.up[i, j] * 100)) & (close <= lim)
        np.testing.assert_array_equal(
            buys.external, np.where(allowed, buys.submitted, 0)
        )
        sells = orders.loc[orders.clock.eq("sell_close") & orders.external.lt(0)]
        assert (market.cl[sells.i, sells.j] > market.down[sells.i, sells.j]).all()
    elif clock == "D_close" or clock == "D_nextopen":
        assert (b.budget_cents == b.confirmed_cents).all() and (
            b.reserved_cents <= b.budget_cents
        ).all()
        assert (b.i - b.freeze_i == int(clock == "D_nextopen")).all()
    sell_flows = read_book(task, "flows").query("shares<0")
    prior = read_book(task, "custody")[["i", "p", "j", "shares"]].rename(
        columns={"shares": "prior_listed"}
    )
    prior.i += 1
    frozen_check = sell_flows.merge(prior, how="left", validate="m:1")
    excess = (-frozen_check.shares - frozen_check.prior_listed.fillna(0)).clip(lower=0)
    assert excess.sum() == 0, (task, "sale exceeding signal-close inventory")
    row["shares_sold_beyond_signal_inventory"] = excess.sum()
    s = read_book(task, "sleeves")
    pivot = s.pivot(index="i", columns="p", values="earmark").sort_index()
    legs = (
        s.assign(
            nav=s.cash + s.earmark + s.stock_value + s.receivable,
            leg=np.where(s.p < 5, "ridge", "h5"),
        )
        .groupby(["i", "leg"])
        .nav.sum()
        .unstack()
    )
    np.testing.assert_allclose(legs.sum(axis=1), daily.nav, atol=0.005, rtol=0)
    transfers = read_book(task, "transfers")
    groups = {k: list(g.itertuples()) for k, g in transfers.groupby("i")}
    corridor = CorridorTransferState(
        ridge_earmarked_cents=(0,) * 5, h5_earmarked_cents=(0,) * 5
    )
    ledger = []
    monitor = []
    locked_error = 0
    for ix, (i, day) in enumerate(daily.iterrows()):
        old = corridor
        sent = 0
        net = 0.0
        for e in groups.get(i, []):
            p, amt = int(e.p), int(e.cents)
            if e.event == "released":
                corridor, release = release_earmark_at_rotation(
                    corridor, "ridge" if p < 5 else "h5", p % 5
                )
                assert amt == release
                ledger.append((i, p, "release", amt))
            else:
                assert e.event == "withheld" and corridor.direction == (
                    "ridge_to_h5" if p < 5 else "h5_to_ridge"
                )
                corridor, withheld, tranche = withhold_and_split_tranche(corridor, amt)
                assert withheld == amt == sum(tranche)
                sent += amt
                net += (-amt if p < 5 else amt) / 100
                ledger.append((i, p, "transfer_out", amt))
                for k, n in enumerate(tranche):
                    if n:
                        ledger.append((i, k + (5 if p < 5 else 0), "earmark_in", n))
        lock = (
            np.array(corridor.ridge_earmarked_cents + corridor.h5_earmarked_cents) / 100
        )
        locked_error = max(locked_error, np.abs(lock - pivot.iloc[ix].to_numpy()).max())
        r, h = legs.at[i, "ridge"], legs.at[i, "h5"]
        if mode == "band" and i < daily.index.max():
            corridor = evaluate_corridor_close(corridor, round(r * 100), round(h * 100))
        monitor.append(
            (
                i,
                day.date,
                r / (r + h),
                corridor.direction,
                corridor.remaining_cents,
                bool(
                    mode == "band"
                    and i < daily.index.max()
                    and issue_event(old, corridor, sent)
                ),
                sent,
                net,
            )
        )
    assert locked_error < 0.005
    row["earmark_error"] = locked_error
    save(
        pd.DataFrame(ledger, columns="i sleeve event cents".split()),
        path / "transfer_ledger.parquet",
    )
    save(
        pd.DataFrame(
            monitor,
            columns="i date ridge_weight direction remaining_cents trigger withheld_cents net_to_ridge_CNY".split(),
        ),
        path / "corridor.parquet",
    )
    return row


if __name__ == "__main__":
    from paths47 import PRIVATE

    market = load_market()
    observed = (
        pd.read_parquet(PRIVATE / "close.parquet")
        .reindex(index=parent.DAYS, columns=market.symbols)
        .to_numpy()
    )
    audit50.market = market
    audit50.market_dates = parent.DAYS.strftime("%Y-%m-%d").to_numpy()
    with mp.get_context("fork").Pool(8) as pool:
        result = pool.map(audit_clock, matrix(), chunksize=1)
    save(pd.DataFrame(result), OUT / "accounting_audit.csv")
    bridge = []
    overrides = []
    for mode, tariff in (("drift", "base"), ("band", "base"), ("drift", "tariff")):
        target = ("raw_open", mode, 0, tariff)
        old = oldpath("raw_open", mode, 0, "tariff" if tariff == "tariff" else None)
        a = pd.read_parquet(old / "daily.parquet")
        b = read_book(target, "daily")
        pos = pd.read_parquet(old / "custody.parquet")[
            ["i", "p", "j", "shares"]
        ].rename(columns={"shares": "prior_listed"})
        pos.i += 1
        f = (
            pd.read_parquet(old / "flows.parquet")
            .query("shares<0")
            .merge(pos, how="left", validate="m:1")
        )
        f["beyond_signal_inventory"] = (-f.shares - f.prior_listed.fillna(0)).clip(
            lower=0
        )
        f = f.loc[f.beyond_signal_inventory > 0].assign(mode=mode, tariff=tariff)
        overrides.append(f)
        bridge.append(
            dict(
                mode=mode,
                tariff=tariff,
                phase=0,
                sealed_nav=a.nav.iloc[-1],
                followup_nav=b.nav.iloc[-1],
                difference_CNY=b.nav.iloc[-1] - a.nav.iloc[-1],
                sealed_fill=a.matched.sum() / a.plan.sum(),
                followup_fill=b.matched.sum() / b.plan.sum(),
                sealed_overnight_share_additions_sold=f.beyond_signal_inventory.sum(),
                affected_source_rows=len(f),
                followup_excess_shares=0,
            )
        )
    save(pd.DataFrame(bridge), OUT / "F0/raw_open_legacy_comparison.csv")
    save(
        pd.concat(overrides, ignore_index=True),
        OUT / "F0/legacy_newly_listed_sales.csv",
    )

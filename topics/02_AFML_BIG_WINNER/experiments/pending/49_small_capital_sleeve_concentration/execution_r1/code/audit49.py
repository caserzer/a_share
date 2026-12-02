"""Rebuild cash, custody and receivables and replay the sealed-ticket conditions from ledgers."""

import numpy as np
import pandas as pd
from inputs49 import parent
from portfolio49 import legs

KEY = ["i", "phase", "j"]


def maxerr(series):
    return float(series.abs().max()) if len(series) else 0.0


def audit_book(m, path, info):
    def read(name):
        return pd.read_parquet(path / (name + ".parquet"))

    d = read("daily").set_index("i", verify_integrity=True)
    o = read("orders").set_index(["i", "j"], verify_integrity=True)
    at = read("allocations").set_index(KEY, verify_integrity=True)
    st = read("sleeves").set_index(["i", "phase"], verify_integrity=True)
    h = read("custody").set_index(KEY, verify_integrity=True)
    ac = read("actions")
    frozen = read("frozen")
    cap = info["capital"]
    a, b = d.index[[0, -1]]
    assert (
        d.index.tolist() == list(range(a, b + 1))
        and len(d) == info["expected"] == info["days"]
    )
    assert pd.to_datetime(d.date).tolist() == parent.DAYS[a : b + 1].tolist()
    layout = legs(info["arm"].split("_")[0])
    initial = np.array([cap * w / s for _, s, _, w in layout for _ in range(s)])
    assert len(st) == len(d) * len(initial)
    assert d.unpriced.sum() == 0
    ext = at.external.groupby(level=["i", "j"]).sum().reindex(o.index, fill_value=0)
    assert (ext == o.external).all()
    fee = o.commission + o.transfer + o.stamp
    np.testing.assert_allclose(
        at.fee.groupby(level=["i", "j"]).sum().reindex(o.index, fill_value=0),
        fee,
        atol=1e-8,
        rtol=0,
    )
    np.testing.assert_allclose(
        fee.groupby(level="i").sum().reindex(d.index, fill_value=0),
        d.fee,
        atol=1e-7,
        rtol=0,
    )
    iids = o.index.get_level_values("i").to_numpy()
    jids = o.index.get_level_values("j").to_numpy()
    np.testing.assert_allclose(o.price, m.op[iids, jids], rtol=0, atol=1e-8)
    rate = 0.00012 if info["variant"] == "tariff" else 0.0003
    amount = o.external.abs() * o.price
    clock = parent.DAYS[iids]

    def charge(r):
        return np.floor(amount * r * 100 + 0.500000001) / 100

    for actual, expected_fee in [
        (o.commission, np.where(amount > 0, np.maximum(5, charge(rate)), 0)),
        (o.transfer, charge(np.where(clock < "2022-04-29", 0.00002, 0.00001))),
        (
            o.stamp,
            np.where(
                o.external < 0, charge(np.where(clock < "2023-08-28", 0.001, 0.0005)), 0
            ),
        ),
    ]:
        np.testing.assert_allclose(actual, expected_fee, rtol=0, atol=1e-8)
    flows = at.reset_index().join(o.price, on=["i", "j"])
    spent = (flows.flow * flows.price + flows.fee).groupby([flows.i, flows.phase]).sum()

    def actions(kind, keys):
        return ac.loc[ac.kind == kind].groupby(keys).amount.sum().astype(float)

    paid = actions("cash_payment", ["i", "phase"]).reindex(st.index, fill_value=0.0)
    earned = actions("cash_entitlement", ["i", "phase"]).reindex(
        st.index, fill_value=0.0
    )
    trans = read("transfers")
    xfer = pd.Series(0.0, index=st.index)
    for row in trans.itertuples():
        xfer.loc[(row.i, row.phase)] += (
            (1 if row.event == "released" else -1) * row.cents / 100
        )
    implied_cash = (paid + xfer - spent.reindex(st.index, fill_value=0.0)).groupby(
        level="phase"
    ).cumsum() + initial[st.index.get_level_values("phase")]
    casherr = maxerr(implied_cash - st.cash)
    casherr = max(
        casherr, maxerr((st.cash + st.earmark).groupby(level="i").sum() - d.cash)
    )
    aggregate_cash = (
        cap
        + (
            paid.groupby(level="i").sum()
            - (o.external * o.price + fee)
            .groupby(level="i")
            .sum()
            .reindex(d.index, fill_value=0.0)
        ).cumsum()
    )
    casherr = max(casherr, maxerr(aggregate_cash - d.cash))
    recerr = maxerr((earned - paid).groupby(level="phase").cumsum() - st.receivable)
    recerr = max(recerr, maxerr(st.receivable.groupby(level="i").sum() - d.receivable))
    naverr = maxerr(d.nav - d.cash - d.receivable - d.stock_value)
    assert st.cash.min() >= -1e-7
    # Sparse overnight lag also checks liquidation rows where a holding disappears.
    prev = h.reset_index()
    prev.i += 1
    prev = prev.loc[prev.i <= b].set_index(KEY)
    prior = prev.shares.astype(float)
    listed = actions("listed_shares", KEY)
    opening = prior.add(listed, fill_value=0.0)
    for name in ["conversion_out", "conversion_in"]:
        opening = opening.add(actions(name, KEY), fill_value=0.0)
    shares = opening.add(at.flow, fill_value=0.0)
    shareerr = maxerr(shares.subtract(h.shares, fill_value=0.0))
    pend = prev.pending.add(actions("share_entitlement", KEY), fill_value=0.0).subtract(
        listed, fill_value=0.0
    )
    shareerr = max(shareerr, maxerr(pend.subtract(h.pending, fill_value=0.0)))
    t = h.reset_index()
    marks = m.cl[t.i, t.j].copy()
    end = t.i == b
    marks[end] = m.op[t.i[end], t.j[end]]
    assert np.isfinite(marks).all()
    priced = (
        ((t.shares + t.pending) * marks)
        .groupby([t.i, t.phase])
        .sum()
        .reindex(st.index, fill_value=0)
    )
    stockerr = max(
        maxerr(priced - st.stock_value),
        maxerr(priced.groupby(level="i").sum() - d.stock_value),
    )
    np.testing.assert_allclose(
        np.array([casherr, recerr, naverr, stockerr]), 0.0, atol=0.004999, rtol=0
    )
    assert shareerr == 0
    # Reconstruct broker matched turnover and signed same-state excess independently.
    v = flows.copy()
    inv = opening.reindex(at.index, fill_value=0).to_numpy()
    v["permitted"] = (
        np.maximum(v.plan, 0) * m.buy[v.i, v.j]
        + np.minimum(np.maximum(v.plan, -inv), 0) * m.sell[v.i, v.j]
    )
    net = (
        v.groupby(["i", "j"])[["plan", "permitted"]]
        .sum()
        .reindex(o.index, fill_value=0)
    )
    direction = np.sign(net.plan)
    planned = net.plan.abs() * o.price
    trad = np.minimum(planned, (direction * net.permitted * o.price).clip(lower=0))

    def match(q):
        return np.minimum(trad, (direction * q * o.price).clip(lower=0))

    np.testing.assert_allclose(
        o[["plan", "tradable", "matched"]].to_numpy(),
        np.column_stack((planned, trad, match(o.external))),
        rtol=0,
        atol=1e-7,
    )
    delta = (o.external - o.base_external) * o.price - direction * (
        o.matched - match(o.base_external)
    )
    np.testing.assert_allclose(delta, o.topup_offplan_delta, atol=1e-7, rtol=0)
    for column in ("plan", "tradable", "matched"):
        np.testing.assert_allclose(
            o[column].groupby(level="i").sum().reindex(d.index, fill_value=0),
            d[column],
            rtol=0,
            atol=1e-6,
        )
    if len(frozen):
        f = frozen.set_index(KEY, verify_integrity=True)
        assert np.array_equal(f.signal_i, f.index.get_level_values("i") - 1)
        assert np.array_equal(
            f.limit_cents,
            np.rint(m.cl[f.signal_i, f.index.get_level_values("j")] * 100),
        )
        assert (f.prior == prior.reindex(f.index, fill_value=0)).all()
        changes = opening.subtract(prior, fill_value=0)
        stale = changes.ne(0).groupby(level=["i", "j"]).any()
        fr = f.reset_index()
        fr["stale"] = stale.reindex(
            pd.MultiIndex.from_frame(fr[["i", "j"]]), fill_value=False
        ).to_numpy()
        op = np.rint(m.op[fr.i, fr.j] * 100)
        buy = (~fr.stale) & m.buy[fr.i, fr.j] & (op <= fr.limit_cents)
        sell = (~fr.stale) & m.sell[fr.i, fr.j] & (op >= fr.limit_cents)
        for tag in ["base", "final"]:
            ext = fr[tag + "_ext"]
            e = ext.where(((ext > 0) & buy) | ((ext < 0) & sell), 0)
            q = e.groupby([fr.i, fr.j]).sum()
            reported = o.external if tag == "final" else o.base_external
            assert maxerr(q.subtract(reported, fill_value=0)) == 0
            if tag == "final":
                flow = e + fr.final_cross.where(buy & sell, 0)
                observed = flow.groupby([fr.i, fr.phase, fr.j]).sum()
                assert maxerr(observed.subtract(at.flow, fill_value=0)) == 0
            raw_net = ext.groupby([fr.i, fr.j]).sum()
            inventory = (
                opening.groupby(level=["i", "j"])
                .sum()
                .reindex(raw_net.index, fill_value=0)
            )
            stale_ord = stale.reindex(raw_net.index, fill_value=False)
            qty = raw_net.abs()
            star = m.star[raw_net.index.get_level_values("j")]
            assert (
                (qty == 0)
                | stale_ord
                | ((raw_net < 0) & (qty == inventory))
                | np.where(star, qty >= 200, qty % 100 == 0)
            ).all()
        lastcash = st.groupby(level="phase").cash.shift()
        lastcash.loc[a] = initial
        assert ((lastcash * 100 + 1e-6) >= st.reserve_cents).all()
    return dict(
        **info,
        max_unexplained_shares=shareerr,
        cash_error=casherr,
        claim_error=recerr,
        stock_error=stockerr,
        nav_error=naverr,
        min_sleeve_cash=st.cash.min(),
        sealed_rows=len(frozen),
        order_rows=len(o),
        ordinary_close_days=len(d) - 1,
    )

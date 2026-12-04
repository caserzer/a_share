from shared53 import OUT, csv, folder, old, read
import numpy as np
import pandas as pd


def analyze(name, ph):
    new = name != "P00"
    path = folder(name, ph) if new else old(name, ph)
    d = read(path, "daily")
    s = read(path, "sleeves")
    s["value"] = s[["cash", "earmark", "receivable", "stock_value"]].sum(axis=1)
    s["leg"] = np.where(s.p < 5, "ridge", "h5")
    ix = d.set_index("i").date
    if new:
        req = read(path, "parking_requests").set_index("request_id")
        dep = read(path, "parking_deposits")
        a = read(path, "parking_assignments")
        p = read(path, "parking_payments")
        l = read(path, "parking_locks")
        bal = read(path, "parking_balances").set_index("i")
        for leg in ["ridge", "h5"]:
            running = (
                dep[dep.leg.eq(leg)]
                .groupby("i")
                .cents.sum()
                .reindex(ix.index, fill_value=0)
                .cumsum()
            )
            minus = (
                a[a.leg.eq(leg)]
                .groupby("assigned_session")
                .cents.sum()
                .reindex(ix.index, fill_value=0)
                .cumsum()
            )
            np.testing.assert_array_equal(running - minus, bal[leg])
        liab = (
            a.groupby("assigned_session")
            .cents.sum()
            .reindex(ix.index, fill_value=0)
            .cumsum()
        )
        paid = (
            p.groupby("paid_session")
            .cents.sum()
            .reindex(ix.index, fill_value=0)
            .cumsum()
        )
        np.testing.assert_array_equal(liab - paid, bal.locked)
        np.testing.assert_array_equal(
            l.groupby("i").cents.sum().reindex(ix.index, fill_value=0), bal.locked
        )
        p = p.rename(columns={"paid_sleeve": "local", "paid_session": "i"})
        a = a.rename(columns={"assigned_session": "i"})
        req["date"] = req.i.map(ix)
        req["deposit"] = (
            dep.groupby("request_id").cents.sum().reindex(req.index, fill_value=0)
        )
        req["assigned"] = (
            a.groupby("request_id").cents.sum().reindex(req.index, fill_value=0)
        )
        req["same_day"] = (
            p[p.wait.eq(0)]
            .groupby("request_id")
            .cents.sum()
            .reindex(req.index, fill_value=0)
        )
        req["paid_cutoff"] = (
            p.groupby("request_id").cents.sum().reindex(req.index, fill_value=0)
        )
    else:
        t = read(path, "treasury")
        moves = read(path, "treasury_transfers")
        moves["leg"] = np.where(moves.p < 5, "ridge", "h5")
        dep = moves[moves.to_fund_cents > 0].assign(cents=lambda g: g.to_fund_cents)
        p = moves[moves.to_fund_cents < 0].assign(
            cents=lambda g: -g.to_fund_cents, local=lambda g: g.p % 5, wait=0
        )
        a = p
        l = pd.DataFrame(columns=["leg", "sleeve", "cents", "i"])
        req = t[t.i < d.i.max()].set_index("i").copy()
        req["request"] = req.requested_cents
        req["deposit"] = req.to_fund_cents.clip(lower=0)
        for k in ["assigned", "same_day", "paid_cutoff"]:
            req[k] = (-req.to_fund_cents).clip(lower=0)
        req["date"] = req.index.map(ix)
    rates = []
    for k in ["deposit", "assigned", "same_day", "paid_cutoff"]:
        mask = req.request.gt(0) if k == "deposit" else req.request.lt(0)
        den = req.loc[mask, "request"].abs()
        num = req.loc[mask, k]
        assert (num >= 0).all() and (num <= den).all()
        rates.append(
            dict(
                metric=k,
                days=mask.sum(),
                requested_cny=den.sum() / 100,
                amount_cny=num.sum() / 100,
                weighted=num.sum() / den.sum(),
                day_mean=(num / den).mean(),
            )
        )
    credit = (
        p.assign(p=p.local + (p.leg == "h5") * 5).groupby(["i", "p"]).cents.sum() / 100
    )
    s = s.sort_values(["p", "i"])
    if new and not l.empty:
        owned = l.dropna(subset=["sleeve"]).copy()
        owned["p"] = owned.sleeve + (owned.leg == "h5") * 5
        s = s.join(
            (owned.groupby(["i", "p"]).cents.sum() / 100).rename("owned"), on=["i", "p"]
        )
        s["value"] += s.owned.fillna(0)
    s["prior"] = (
        s.groupby("p").value.shift().fillna(s.leg.map({"ridge": 700000, "h5": 300000}))
    )
    amounts = (
        s.set_index(["i", "p"]).join(credit.rename("credit")).dropna(subset=["credit"])
    )
    amounts["prior"] = (amounts.prior * 100).round() / 100
    amounts["ratio"] = amounts.credit / amounts.prior.where(amounts.prior > 0)
    legs = []
    for leg, initial in [("ridge", 3500000), ("h5", 1500000)]:
        ss = s[(s.i == ix.index[-1]) & (s.leg == leg)]
        held = ss.value.sum()
        if new:
            held += (
                l[(l.i == ix.index[-1]) & (l.leg == leg) & l.sleeve.isna()].cents.sum()
                / 100
            )
        net = (a[a.leg == leg].cents.sum() - dep[dep.leg == leg].cents.sum()) / 100
        legs.append(dict(leg=leg, ending=held, net_flow=net, pnl=held - initial - net))
    reserve = (
        bal.iloc[-1][["ridge", "h5"]].sum() / 100 if new else t.reserve_cash.iloc[-1]
    )
    net = -sum(x["net_flow"] for x in legs)
    legs.append(dict(leg="reserve", ending=reserve, net_flow=net, pnl=reserve - net))
    assert abs(sum(x["pnl"] for x in legs) - (d.nav.iloc[-1] - 5e6)) < 0.005
    ri, rp = amounts.ratio.idxmax()
    vi, vp = amounts.credit.idxmax()
    metrics = dict(
        max_ratio=amounts.ratio.max(),
        ratio_cny=amounts.credit.loc[ri, rp],
        ratio_day=ix[ri],
        ratio_sleeve=rp,
        max_cny=amounts.credit.max(),
        max_day=ix[vi],
        max_sleeve=vp,
        zero_denominator=(amounts.prior == 0).sum(),
        paid_claims=len(p),
        mean_wait=p.wait.mean(),
        cny_weighted_wait=np.average(p.wait, weights=p.cents),
        max_wait=p.wait.max(),
        censored_cny=(bal.locked.iloc[-1] / 100 if new else 0),
        net=d.nav.iloc[-1] / 5e6 - 1,
    )
    if new:
        req.reset_index().to_parquet(
            OUT / f"{name}_p{ph}_request_outcomes.parquet", index=False
        )
    return rates, legs, metrics


if __name__ == "__main__":
    rates = []
    legs = []
    ms = []
    for name in ["P00", "P_LEG", "P_SLEEVE"]:
        for ph in (0, 1):
            key = dict(arm=name, phase=ph)
            r, l, m = analyze(name, ph)
            rates.extend(key | x for x in r)
            legs.extend(key | x for x in l)
            ms.append(key | m)
    csv("parking_rates", rates)
    csv("parking_legs", legs)
    csv("parking_concentration", ms)

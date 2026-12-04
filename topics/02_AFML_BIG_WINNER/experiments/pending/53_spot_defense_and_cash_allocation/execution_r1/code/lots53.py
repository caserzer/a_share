from collections import defaultdict
from shared53 import CFG, OUT, ROOT, csv, old, read, rt
import numpy as np
import pandas as pd
from contract53 import allocate_cents


def run(ph, m, q):
    d = old("C00", ph)
    flows = read(d, "flows")
    actions = read(d, "actions")
    daily = read(d, "daily")
    byday = {k: g for k, g in flows.groupby("i")}
    acts = {k: g for k, g in actions.groupby("i")}
    vols = q.pct_change(fill_method=None).rolling(20).std() * 252**0.5
    falls = q.pct_change(5, fill_method=None)
    batches = []
    inventory = defaultdict(list)
    records = {}
    selections = read(d, "selections")

    def group(i, j):
        v, r = vols.iat[i - 1, j], falls.iat[i - 1, j]
        if not np.isfinite(v + r):
            return "insufficient_history"
        return (
            ("both" if r < -0.1 else "high_vol_only")
            if v > 0.4
            else ("sharp_fall_only" if r < -0.1 else "neither")
        )

    selections["group"] = [group(x.i, x.j) for x in selections.itertuples()]
    selections["leg"] = np.where(selections.p < 5, "ridge", "h5")
    filled = set(map(tuple, flows.loc[flows.shares > 0, ["i", "p", "j"]].to_numpy()))
    selections["new_buy"] = [(x.i, x.p, x.j) in filled for x in selections.itertuples()]
    for day in daily.itertuples():
        i = day.i
        if i in acts:
            for ev in acts[i].itertuples():
                p, j = ev.p, ev.j
                if ev.kind in ("payment", "listed"):
                    continue
                if ev.kind == "conversion_out":
                    oldlots = [z for z in inventory[p, j] if z["qty"]]
                    newj = m.conversions[i][1]
                    received = (
                        acts[i]
                        .query("p==@p and j==@newj and kind=='conversion_in'")
                        .value.sum()
                    )
                    ns = allocate_cents(int(received), [z["qty"] for z in oldlots])
                    for z, n in zip(oldlots, ns):
                        z["qty"] = n
                        z["mark_j"] = newj
                        inventory[p, newj].append(z)
                    inventory[p, j] = []
                elif ev.kind == "conversion_in":
                    continue
                else:
                    matches = [
                        r
                        for jj, r, div, pay, ratio, listing in m.actions[i]
                        if jj == j and (div if ev.kind == "entitlement" else ratio)
                    ]
                    assert len(matches) == 1, (i, p, j, ev.kind, matches)
                    owners = records[matches[0], p, j]
                    weights = [qty for z, qty in owners]
                    if ev.kind == "entitlement":
                        for z, n in owners:
                            z["dividend"] += ev.value * n / sum(weights)
                    elif ev.kind == "share_entitlement":
                        for (z, n), add in zip(
                            owners, allocate_cents(int(ev.value), weights)
                        ):
                            z["pending"] += add
                    else:
                        raise ValueError(ev.kind)
            for ev in acts[i].query("kind=='listed'").itertuples():
                remaining = int(ev.value)
                for z in inventory[ev.p, ev.j]:
                    qty = min(z["pending"], remaining)
                    z["qty"] += qty
                    z["pending"] -= qty
                    remaining -= qty
                assert remaining == 0
        if i in byday:
            for f in byday[i].itertuples():
                p, j = f.p, f.j
                if f.shares > 0:
                    z = dict(
                        phase=ph,
                        leg="ridge" if p < 5 else "h5",
                        sleeve=p,
                        instrument=m.symbols[j],
                        entry=i,
                        group=group(i, j),
                        qty=int(f.shares),
                        pending=0,
                        mark_j=j,
                        cost=f.price * f.shares + f.fee,
                        basis=f.price * f.shares + f.fee,
                        fees=f.fee,
                        sales=0.0,
                        dividend=0.0,
                    )
                    batches.append(z)
                    inventory[p, j].append(z)
                else:
                    remain = -int(f.shares)
                    for z in inventory[p, j]:
                        if not remain:
                            break
                        n = min(remain, z["qty"])
                        fee = f.fee * n / -f.shares
                        if n:
                            z["basis"] -= z["basis"] * n / (z["qty"] + z["pending"])
                        z["qty"] -= n
                        z["sales"] += n * f.price - fee
                        z["fees"] += fee
                        remain -= n
                    assert remain == 0, (i, p, j, remain)
        for j in m.records[i]:
            for p in range(10):
                records[i, p, j] = [(z, z["qty"]) for z in inventory[p, j] if z["qty"]]
    for z in batches:
        qty = z["qty"] + z["pending"]
        z["terminal_value"] = qty * m.op[daily.i.iloc[-1], z["mark_j"]] if qty else 0.0
        z["unrealized"] = z["terminal_value"] - z["basis"]
        z["realized"] = z["sales"] + z["dividend"] - (z["cost"] - z["basis"])
        z["pnl"] = z["sales"] + z["terminal_value"] + z["dividend"] - z["cost"]
        z["closed"] = not qty
    frame = pd.DataFrame(batches)
    assert not frame.duplicated(["sleeve", "instrument", "entry"]).any()
    sl = read(d, "sleeves")
    end = sl[sl.i == daily.i.iloc[-1]]
    rows = []
    for leg, g in frame.groupby("leg"):
        sub = end[(end.p < 5) == (leg == "ridge")]
        actual = sub[["cash", "earmark", "stock_value", "receivable"]].sum().sum() - (
            3500000 if leg == "ridge" else 1500000
        )
        assert abs(actual - g.pnl.sum()) < 0.005, (leg, actual, g.pnl.sum())
        closed = g[g.closed]
        lo, hi = (closed.pnl / closed.cost).quantile([0.05, 0.95])
        for label in CFG["sealed_diagnostics"]["g01_attribution"]["groups"]:
            h = g[g.group == label]
            r = h.pnl / h.cost
            sel = selections[(selections.leg == leg) & (selections.group == label)]
            rows.append(
                dict(
                    phase=ph,
                    leg=leg,
                    group=label,
                    selected=len(sel),
                    funded=len(h),
                    no_new_buy=(~sel.new_buy).sum(),
                    retained_no_buy=(sel.incumbent & ~sel.new_buy).sum(),
                    principal=h.cost.sum(),
                    fees=h.fees.sum(),
                    net_pnl=h.pnl.sum(),
                    closed_pnl=h[h.closed].pnl.sum(),
                    open_batch_pnl=h[~h.closed].pnl.sum(),
                    realized_net=h.realized.sum(),
                    marked_open=h.unrealized.sum(),
                    open_batches=(~h.closed).sum(),
                    tail_overlap=(h.closed & (r >= hi) & (r <= lo)).sum(),
                    positive=h.pnl.clip(lower=0).sum(),
                    negative=h.pnl.clip(upper=0).sum(),
                    p05=lo,
                    p95=hi,
                    low_n=(h.closed & (r <= lo)).sum(),
                    high_n=(h.closed & (r >= hi)).sum(),
                    low_pnl=h[h.closed & (r <= lo)].pnl.sum(),
                    high_pnl=h[h.closed & (r >= hi)].pnl.sum(),
                    unattributed_leg_residual=actual - g.pnl.sum(),
                )
            )
    frame.to_parquet(OUT / f"g01_lots_p{ph}.parquet", index=False)
    return rows


if __name__ == "__main__":
    m = rt.engine.native.load_market()
    q = pd.read_parquet(ROOT / CFG["sources"]["adjusted_close_history"]).reindex(
        index=rt.engine.parent.DAYS, columns=m.symbols
    )
    csv("g01_attribution", run(0, m, q) + run(1, m, q))

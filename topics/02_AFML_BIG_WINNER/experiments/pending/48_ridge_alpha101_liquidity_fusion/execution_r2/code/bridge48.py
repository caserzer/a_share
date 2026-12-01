"""One-open counterfactuals on EP46's state, plus cash/share roll-forwards on both live paths."""

from collections import defaultdict
import inspect
import textwrap
import multiprocessing as mp
import pandas as pd
import numpy as np
from types import SimpleNamespace
from account48 import (
    DAYS,
    F0,
    RESULT,
    Market,
    allocate,
    clear,
    frames,
    plan_open,
    save_rows,
)
from f0 import E46
import legacy48 as legacy

PHASES = 15
CAP = 20000000
LEGS = np.array([10] * 10 + [5] * 5)
LABELS = [
    "ep46",
    "tradability",
    "lots_and_fees",
    "cash_feedback",
    "target_and_marks",
    "corporate_clock",
    "ep48_carried_state",
]


def old_matcher():
    source = inspect.getsource(legacy.y.trade)
    start = source.index("            jobs = []")
    end = source.index("            if cash.min() < -1:", start)
    block = textwrap.indent(textwrap.dedent(source[start:end]), "    ")
    pre = """def clear_old(vectors, pos, cash_in, op, date, buy, sell, star):
    from collections import defaultdict
    cash=np.rint(cash_in*100).astype('int64')
    books=[{j:(int(row[j]),0) for j in np.flatnonzero(row)} for row in pos]
    legs_by_symbol=defaultdict(list)
    for j in sorted(vectors):
        for p,q in enumerate(vectors[j]):
            if (q>0 and buy[j]) or (q<0 and sell[j]):
                legs_by_symbol[j].append((p,q,0))
    src={'star':star}
    before_stock=pos.sum(axis=0)
    day=date;detail=True;tariff='full';allocations=[];orders=[]
    day_stock_flow=defaultdict(int)
"""
    env = dict(vars(legacy.y), m=SimpleNamespace(symbols=market.symbols))
    exec(
        compile(
            pre + block + "    return allocations, cash/100\n",
            legacy.y.__file__,
            "exec",
        ),
        env,
    )
    return env["clear_old"]


def grouped(frame, col):
    return {k: v for k, v in frame.groupby(col, sort=False)}


def pos_due(frame):
    pos = np.zeros((PHASES, len(market.symbols)))
    due = np.zeros_like(pos, int)
    if frame is not None:
        pos[frame.phase, frame.j] = frame.shares
        due[frame.phase, frame.j] = frame.due
    return pos, due


def flowdict(rows):
    result = {}
    for _, p, j, q, ext, fee in rows:
        if j not in result:
            result[j] = np.zeros((3, PHASES))
        result[j][:, p] += [q, ext, fee / 100]
    return result


def filldict(fills):
    return {
        j: np.array([f[0], f[1], f[3]])
        for j, f in fills.items()
        if np.any(f[0]) or np.any(f[1])
    }


def output_equal(left, right):
    for j in set(left) | set(right):
        np.testing.assert_allclose(
            left.get(j, 0.0), right.get(j, 0.0), atol=1e-8, rtol=0
        )


def bridge_segment(seg):
    native = E46 / "followup_v2/results/E2a/mix/20000000/full"
    scope = f"seg{seg}"
    local = F0 / "legacy" / scope
    new = RESULT / "books/M2" / str(CAP) / str(seg)

    def legacy_data(name, native_source=False):
        path = native if native_source else local
        df = pd.read_parquet(path / (name + ".parquet"))
        if native_source:
            df = df[df.scope == scope].copy()
        df["i"] = DAYS.get_indexer(pd.to_datetime(df.date))
        if "stock" in df:
            df["j"] = mapping[df.stock]
        return df

    def byday(name, native_source=False):
        return grouped(legacy_data(name, native_source), "i")

    def current(name):
        return pd.read_parquet(new / (name + ".parquet"))

    stock, oldcash, requests = byday("stock"), byday("cash"), byday("demand")
    close_stock, close_cash = byday("close_stock"), byday("close_cash")
    hist_alloc = byday("allocations", True)
    od = legacy_data("daily", True).set_index("i")
    old_actions = legacy_data("actions", True)
    newpos, newcash = (
        grouped(current("opening_stock"), "i"),
        grouped(current("opening_cash"), "i"),
    )
    newalloc = grouped(current("allocations"), "i")
    nd = current("daily").set_index("i")
    ac = current("actions")
    pay = ac[ac.kind == "cash_payment"].groupby("i").amount.sum()
    share_changes = grouped(
        ac[ac.kind.isin(["conversion_in", "conversion_out", "listed_shares"])], "i"
    )
    oldpay = (
        old_actions[old_actions.event == "cash_cent"]
        .groupby("settle")
        .entitlement.sum()
        / 100
    )
    oldpay.index = pd.to_datetime(oldpay.index)
    oldstock_changes = defaultdict(list)
    for v in old_actions.itertuples():
        j = market.symbols.get_loc(v.instrument)
        if v.event == "merger":
            oldstock_changes[v.i].append((v.phase, j, -v.holder_shares))
        if v.event in ("bonus", "merger"):
            dest = (
                {"SH600837": "SH601211", "SH601989": "SH600150"}.get(
                    v.instrument, v.instrument
                )
                if v.event == "merger"
                else v.instrument
            )
            oldstock_changes[DAYS.searchsorted(pd.Timestamp(v.settle))].append(
                (v.phase, market.symbols.get_loc(dest), v.entitlement)
            )
    n = len(market.symbols)
    zero = np.zeros((PHASES, n))
    flat = np.zeros((3, PHASES))
    prev_legacy = zero.copy()
    prev_new = zero.copy()
    prev_new_cash = np.full(15, 0.0)
    prev_new_cash[:10] = CAP * 0.7 / 10
    prev_new_cash[10:] = CAP * 0.3 / 5
    prev_legacy_cash = prev_new_cash.copy()
    daily = []
    journal = []
    ca_log = []
    # Accrue the EP47 corporate-action clock against *legacy* record-date owners.
    schedules = defaultdict(list)
    credits = defaultdict(list)
    claims = np.zeros(PHASES)
    pending = zero.copy()
    clear_old = old_matcher()
    a, b = od.index.min(), od.index.max()
    assert np.array_equal(od.index, nd.index)
    for i in od.index:
        date = str(DAYS[i].date())
        txdate = date.replace("-", "")
        pos, due = pos_due(stock.get(i))
        cash = oldcash[i].sort_values("phase").cash_cents.to_numpy() / 100
        np0, ndue = pos_due(newpos.get(i))
        nc = newcash[i].sort_values("phase")
        ncash = nc.cash.to_numpy()
        npending = zero.copy()
        if i in newpos:
            rs = newpos[i]
            npending[rs.phase, rs.j] = rs.pending
        # Prove the state changes charged to earlier days and to current action events.
        before = prev_legacy.copy()
        for p, j, v in oldstock_changes[i]:
            before[p, j] += v
        np.testing.assert_array_equal(before, pos)
        before = prev_new.copy()
        if i in share_changes:
            for z in share_changes[i].itertuples():
                before[z.phase, z.j] += z.amount
        np.testing.assert_array_equal(before, np0)
        assert abs(cash.sum() - prev_legacy_cash.sum() - oldpay.get(DAYS[i], 0)) < 0.005
        np.testing.assert_allclose(ncash, prev_new_cash, atol=1e-6, rtol=0)
        oq = {}
        if i in requests:
            for z in requests[i].itertuples():
                if np.isfinite(z.price) and z.price > 0:
                    oq.setdefault(z.j, np.zeros(PHASES))[z.phase] = (
                        z.signed_value / z.price
                    )
        ox = oldmarket["op"][i]
        om = oldmarket["op" if i == b else "cl"][i]
        px = market.op[i]
        mark = px if i == b else market.cl[i]
        legacy_fill, lc = clear_old(
            oq,
            pos,
            cash,
            ox,
            txdate,
            oldmarket["buy"][i],
            oldmarket["sell"][i],
            oldmarket["star"],
        )
        ol = flowdict(legacy_fill)
        ar = hist_alloc.get(i)
        expected = (
            flowdict(
                [
                    (0, z.phase, z.j, z.shares, z.external, z.fee_cent)
                    for z in ar.itertuples()
                ]
            )
            if ar is not None
            else {}
        )
        output_equal(ol, expected)
        np.testing.assert_allclose(
            lc,
            close_cash[i].sort_values("phase").cash_cents / 100,
            atol=0.00001,
            rtol=0,
        )
        fl, fc = clear_old(
            oq, pos, cash, ox, txdate, market.buy[i], market.sell[i], market.star
        )
        stages = [
            (ol, lc, pos, om, od.loc[i, "claims"]),
            (flowdict(fl), fc, pos, om, od.loc[i, "claims"]),
        ]
        for feedback in [False, True]:
            endcas, ff, _ = clear(
                oq,
                pos,
                cash,
                ox,
                market.buy[i],
                market.sell[i],
                market.star,
                date,
                market.symbols,
                feedback=feedback,
            )
            stages.append((filldict(ff), endcas, pos, om, od.loc[i, "claims"]))

        def new_clear(pp, dd, cc, receiv, ppending):
            _, intent, _, _ = plan_open(
                "M2",
                LEGS,
                i,
                a,
                b,
                groups.get(i),
                pp,
                dd,
                cc,
                receiv,
                ppending,
                px,
                market.buy[i],
                market.sell[i],
                date,
            )
            endcas, ff, _ = clear(
                intent,
                pp,
                cc,
                px,
                market.buy[i],
                market.sell[i],
                market.star,
                date,
                market.symbols,
            )
            return filldict(ff), endcas

        nf, ec = new_clear(pos, due, cash, np.zeros(PHASES), zero)
        stages.append((nf, ec, pos, mark, od.loc[i, "claims"]))
        # Same legacy previous close, new events with owners as of the actual record date.
        cp, cd = pos_due(close_stock.get(i - 1) if i > a else None)
        if i in market.conversions:
            old, dest, ratio = market.conversions[i]
            owners = cp[:, old].copy()
            if owners.sum():
                cp[:, dest] += allocate(
                    int(np.floor(owners.sum() * ratio + 1e-8)), owners
                )
                cp[:, old] = 0
                cd[:, dest] = np.where(
                    owners > 0, np.maximum(cd[:, dest], cd[:, old]), cd[:, dest]
                )
        for j, r, div, payday, ratio, listing in market.actions.get(i, []):
            rg = close_stock.get(r)
            if rg is None:
                continue
            owners = pos_due(rg[rg.j == j])[0][:, j]
            if owners.sum() and div:
                val = owners * div
                schedules[payday].append(val)
                claims += val
            if owners.sum() and ratio:
                val = allocate(int(np.floor(owners.sum() * ratio + 1e-8)), owners)
                pending[:, j] += val
                credits[listing].append((j, val))
        for j, val in credits.pop(i, []):
            cp[:, j] += val
            pending[:, j] -= val
        nf, ec = new_clear(cp, cd, prev_legacy_cash, claims, pending)
        paid = np.zeros(PHASES)
        for val in schedules.pop(i, []):
            paid += val
        claims -= paid
        stages.append(
            (nf, ec + paid, cp, mark, claims.sum() + np.nansum(pending * mark))
        )
        nf, ec = new_clear(np0, ndue, ncash, nc.claims.to_numpy(), npending)
        actual = {}
        if i in newalloc:
            for z in newalloc[i].itertuples():
                if z.flow or z.external or z.fee:
                    actual.setdefault(z.j, flat.copy())[:, z.phase] = [
                        z.flow,
                        z.external,
                        z.fee,
                    ]
        output_equal(nf, actual)
        actual_paid = (
            ac[(ac.i == i) & (ac.kind == "cash_payment")].groupby("phase").amount.sum()
        )
        for p, v in actual_paid.items():
            ec[p] += v
        stages.append(
            (nf, ec, np0, mark, nd.loc[i, "receivable"] + np.nansum(npending * mark))
        )
        prev_new_cash = ec.copy()
        prev_legacy_cash = lc.copy()
        prev_new = np0.copy()
        for j, v in nf.items():
            prev_new[:, j] += v[0]
        prev_legacy = pos.copy()
        for j, v in ol.items():
            prev_legacy[:, j] += v[0]
        np.testing.assert_array_equal(prev_legacy, pos_due(close_stock.get(i))[0])
        for num, (f, c, p, mk, claimval) in enumerate(stages):
            values = p.copy()
            for j, v in f.items():
                values[:, j] += v[0]
                for ph in np.flatnonzero(np.any(v != 0, axis=0)):
                    journal.append((i, num, ph, j, *v[:, ph]))
            names = values.sum(axis=0) != 0
            if not np.isfinite(mk[names]).all():
                raise ValueError((date, LABELS[num], "unpriced bridge holding"))
            equity = np.sum(values[:, names] * mk[names])
            net = c.sum() + equity + claimval
            if num in (0, 6):
                ref = od.loc[i] if num == 0 else nd.loc[i]
                assert abs(net - ref.nav) < 0.005 and abs(c.sum() - ref.cash) < 0.005, (
                    date,
                    num,
                    net - ref.nav,
                    c.sum() - ref.cash,
                )
            daily.append((i, date, num, LABELS[num], c.sum(), equity, claimval, net))
        ca_log.append(
            (
                i,
                oldpay.get(DAYS[i], 0),
                pay.get(i, 0),
                float(paid.sum()),
                float((cp - pos).sum()),
                np.abs(cp - pos).sum(),
                np.abs(np0 - cp).sum(),
            )
        )
    dest = F0 / "bridge" / scope
    dest.mkdir(exist_ok=True, parents=True)
    save_rows(dest, "flows", journal, "i stage phase j flow external fee")
    history = pd.DataFrame(
        daily, columns="i date stage label cash equity claims nav".split()
    )
    history["nav_step"] = history.groupby("i").nav.diff()
    history.to_parquet(dest / "daily.parquet", index=False)
    save_rows(
        dest,
        "actions_and_state",
        ca_log,
        "i ep46_payment ep48_payment same_owner_payment same_owner_share_delta same_owner_absolute_share_delta carried_absolute_share_delta",
    )
    return dict(
        segment=seg,
        days=len(od),
        stages=len(LABELS),
        unexplained_shares=0,
        unexplained_cents=0,
        passed=True,
    )


if __name__ == "__main__":
    market = Market("300")
    groups = frames(market)
    names = pd.read_csv(F0 / "legacy/symbols.csv").instrument
    mapping = market.symbols.get_indexer(names)
    assert len(mapping) == len(market.symbols) and set(mapping) == set(
        range(len(mapping))
    )
    rev = np.argsort(mapping)
    with np.load(F0 / "legacy/market.npz") as old:
        oldmarket = {
            k: (old[k][:, rev] if old[k].ndim == 2 else old[k][rev]) for k in old.files
        }
    with mp.get_context("fork").Pool(2) as pool:
        rows = pool.map(bridge_segment, [1, 2])
    pd.DataFrame(rows).to_csv(F0 / "bridge_gate.csv", index=False)

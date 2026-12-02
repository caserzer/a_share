"""Independent event-sourced reconstruction. Missing cells are zero custody only."""

import multiprocessing as mp
from common48f import *
from replay_books import layout


def by_day(df, cols):
    return {i: tuple(g[c].to_numpy() for c in cols.split()) for i, g in df.groupby("i")}


def run(task):
    arm, cap, seg = task
    src = book(arm, cap, seg)
    rel = Path("books") / arm / str(cap) / str(seg)
    read = lambda name: pd.read_parquet(src / (name + ".parquet"))
    d = read("daily")
    af = read("allocations").merge(read("orders")[["i", "j", "price"]], validate="m:1")
    trades = by_day(af, "phase j flow price fee")
    actions = by_day(read("actions"), "phase j kind amount")
    ref_path = (
        (src / "holdings.parquet")
        if arm == "B"
        else OUT / rel / "engine_custody.parquet"
    )
    ref = (
        by_day(pd.read_parquet(ref_path), "phase j shares pending")
        if ref_path.exists()
        else None
    )
    assert ref is not None or arm in [
        "M2_liq_staticQ",
        "M2_liq_long120",
        "M2_liq_ood_guard",
    ]
    hs, cash = layout(arm, cap)
    listed = np.zeros((len(hs), len(m.symbols)), dtype=int)
    pending = listed.copy()
    claims = np.zeros(len(hs))
    legs = phase_leg(arm, np.arange(len(hs)))
    previous = cash.copy()
    stocks = []
    daily = []
    security = []
    oldvalue = np.zeros(len(m.symbols))
    prior_nav = cap
    errors = []
    for row in d.itertuples():
        i = row.i
        mark = m.op[i] if i == d.i.iloc[-1] else m.cl[i]
        fee = np.zeros(len(hs))
        realized = np.zeros(len(m.symbols))
        intraday = np.zeros(len(m.symbols))
        costs = np.zeros(len(m.symbols))
        if i in actions:
            p, j, kind, amount = actions[i]
            for event in np.unique(kind):
                mask = kind == event
                ph, js, val = p[mask], j[mask], amount[mask]
                if event in ("listed_shares", "conversion_in", "conversion_out"):
                    np.add.at(listed, (ph, js), val.astype(int))
                if event in ("listed_shares", "share_entitlement"):
                    np.add.at(
                        pending,
                        (ph, js),
                        val.astype(int) * (-1 if event == "listed_shares" else 1),
                    )
                if event in ("cash_entitlement", "cash_payment"):
                    np.add.at(claims, ph, val * (-1 if event == "cash_payment" else 1))
                    if event == "cash_payment":
                        np.add.at(cash, ph, val)
                    else:
                        np.add.at(realized, js, val)
                if event in ("conversion_in", "conversion_out"):
                    # Reclassify the carrying value across successor tickers.
                    old, new, ratio = m.conversions[i]
                    shares_out = -amount[kind == "conversion_out"].sum()
                    carrying = shares_out * m.cl[i - 1, old]
                    realized[js[0]] += carrying * (
                        1 if event == "conversion_out" else -1
                    )
        if i in trades:
            ph, js, flow, price, fees = trades[i]
            assert np.array_equal(flow, np.rint(flow))
            np.add.at(listed, (ph, js), flow.astype(int))
            np.add.at(cash, ph, -flow * price - fees)
            np.add.at(fee, ph, fees)
            np.add.at(costs, js, fees)
            np.add.at(realized, js, -flow * price - fees)
            traded = flow != 0
            np.add.at(
                intraday, js[traded], flow[traded] * (mark[js[traded]] - price[traded])
            )
        rr = np.zeros_like(listed)
        rp = rr.copy()
        if ref is not None and i in ref:
            ph, js, rs, ru = ref[i]
            rr[ph, js] = rs
            rp[ph, js] = ru
        if ref is not None:
            verify_reconstructed_positions(listed, pending, rr, rp, row.positions)
        else:
            assert np.any((listed + pending) > 0, axis=0).sum() == row.positions
        ph, js = np.where(listed + pending > 0)
        values = (listed[ph, js] + pending[ph, js]) * mark[js]
        assert np.isfinite(values).all()
        stocks.append(
            pd.DataFrame(
                dict(
                    i=i,
                    date=row.date,
                    phase=ph,
                    leg=legs[ph],
                    j=js,
                    instrument=m.symbols[js],
                    shares=listed[ph, js],
                    pending=pending[ph, js],
                    open=m.op[i, js],
                    mark=mark[js],
                    stock_value=values,
                )
            )
        )
        v = np.bincount(ph, weights=values, minlength=len(hs))
        nav = cash + claims + v
        vals = np.bincount(js, weights=values, minlength=len(m.symbols))
        pnl = vals - oldvalue + realized
        assert abs(pnl.sum() - (nav.sum() - prior_nav)) < 0.005
        jj = np.flatnonzero(
            (pnl != 0) | (oldvalue != 0) | (costs != 0) | (intraday != 0)
        )
        security.append(
            pd.DataFrame(
                dict(
                    i=i,
                    j=jj,
                    pnl=pnl[jj],
                    prior_value=oldvalue[jj],
                    trade_pnl=intraday[jj],
                    fee=costs[jj],
                    prior_nav=prior_nav,
                )
            )
        )
        oldvalue = vals
        prior_nav = nav.sum()
        for leg in np.unique(legs):
            mask = legs == leg
            fields = [
                x[mask].sum()
                for x in (
                    cash,
                    claims,
                    v,
                    nav,
                    fee,
                    nav - previous + fee,
                    nav - previous,
                )
            ]
            daily.append((i, row.date, leg, *fields))
        previous = nav.copy()
        diff = np.abs(
            np.array(
                [
                    cash.sum() - row.cash,
                    claims.sum() - row.receivable,
                    v.sum() - row.stock_value,
                    fee.sum() - row.fee,
                    nav.sum() - row.nav,
                ]
            )
        )
        assert diff.max() < 0.005, (arm, seg, row.date, diff)
        errors.append(diff)
    save(pd.concat(stocks), rel / "holdings.parquet")
    save(
        pd.DataFrame(
            daily,
            columns="i date leg cash receivable stock_value nav fee gross_pnl net_pnl".split(),
        ),
        rel / "leg_daily.parquet",
    )
    save(pd.concat(security), rel / "security_pnl.parquet")
    return (
        arm,
        cap,
        seg,
        len(d),
        0 if ref is not None else np.nan,
        0 if ref is not None else np.nan,
        *np.max(errors, axis=0),
    )


if __name__ == "__main__":
    m = parent.Market("300")
    tasks = [(a, CAP, s) for a in ARMS + ["H5_liq_strict_top10_cash"] for s in [1, 2]]
    tasks += [
        (a, c, s)
        for a, c in [
            ("A", 14_000_000),
            ("H5_T10", 6_000_000),
            ("H5_liq_T10", 6_000_000),
        ]
        for s in [1, 2]
    ]
    variant = len(sys.argv) > 1 and sys.argv[1] == "variants"
    if variant:
        tasks = [
            ("M2_liq_" + a, CAP, s)
            for a in ["staticQ", "long120", "ood_guard"]
            for s in [1, 2]
        ]
    with mp.get_context("fork").Pool(8) as pool:
        rows = pool.map(run, tasks)
    save(
        pd.DataFrame(
            rows,
            columns="arm capital segment days listed_error pending_error cash receivable stock_value fee nav".split(),
        ),
        "R1_3/account_reconciliation.csv" if variant else "F0_data/reconciliation.csv",
    )

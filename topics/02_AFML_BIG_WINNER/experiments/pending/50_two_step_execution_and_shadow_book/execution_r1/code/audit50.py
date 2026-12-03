"""Independent reconstruction from external orders, sleeve flows and corporate actions."""

import multiprocessing as mp
import numpy as np
import pandas as pd
from books50 import directory, matrix, load_market
from environment50 import OUT, EP49, verify


def err(a, b):
    x = a.subtract(b, fill_value=0)
    assert np.isfinite(x).all()
    return float(x.abs().max()) if len(x) else 0.0


def audit(task):
    cap, spec, clock, phase, seg, variant = task

    def read(name):
        return pd.read_parquet(directory(task) / (name + ".parquet"))

    daily = read("daily").set_index("i", verify_integrity=True)
    sleeves = read("sleeves").set_index(["i", "p"], verify_integrity=True)
    shares = read("custody").set_index(["i", "p", "j"], verify_integrity=True)
    acts, flows, trans = map(read, ["actions", "flows", "transfers"])
    orders = read("orders").set_index(["i", "j", "clock"], verify_integrity=True)
    assert (
        len(daily) == {1: 1001, 2: 391, 0: 1391}[seg]
        and (daily.index.to_series().diff().dropna() == 1).all()
    )
    assert daily.date.tolist() == market_dates[daily.index].tolist()
    assert shares.shares.ge(0).all() and sleeves.cash.min() >= -1e-7

    def action(kind, keys):
        return acts.loc[acts.kind.eq(kind)].groupby(keys).value.sum().astype(float)

    pair = ["i", "p"]
    triple = pair + ["j"]
    prev = (
        shares.reset_index()
        .assign(i=lambda x: x.i + 1)
        .query("i<=@daily.index.max()")
        .set_index(triple)
    )
    adj = prev.shares.copy()
    for kind in ["conversion_in", "conversion_out", "listed"]:
        adj = adj.add(action(kind, triple), fill_value=0)
    end = adj.add(flows.groupby(triple).shares.sum(), fill_value=0)
    pend = prev.pending.add(action("share_entitlement", triple), fill_value=0).subtract(
        action("listed", triple), fill_value=0
    )
    sherr = max(err(end, shares.shares), err(pend, shares.pending))
    orderkeys = ["i", "j", "clock"]
    assert err(flows.groupby(orderkeys).shares.sum(), orders.external) == 0
    fee_err = err(flows.groupby(orderkeys).fee.sum(), orders.fee)
    fee_err = max(fee_err, err(orders.groupby(level="i").fee.sum(), daily.fee))
    paid = action("payment", pair).reindex(sleeves.index, fill_value=0)
    spent = (
        flows.assign(v=flows.shares * flows.price + flows.fee)
        .groupby(pair)
        .v.sum()
        .astype(float)
    )
    xfer = (
        trans.assign(v=np.where(trans.event == "released", 1, -1) * trans.cents / 100)
        .groupby(pair)
        .v.sum()
        .astype(float)
    )
    cash = (
        paid.add(xfer, fill_value=0)
        .subtract(spent, fill_value=0)
        .reindex(sleeves.index, fill_value=0)
        .groupby(level="p")
        .cumsum()
    )
    r, h = (2, 1) if spec.startswith("C2") else (5, 5)
    cash += np.where(
        sleeves.index.get_level_values("p") < r, 0.7 * cap / r, 0.3 * cap / h
    )
    casherr = max(
        err(cash, sleeves.cash),
        err((sleeves.cash + sleeves.earmark).groupby(level="i").sum(), daily.cash),
    )
    aggregate = (
        cap
        + paid.groupby(level="i")
        .sum()
        .subtract(
            (orders.external * orders.price + orders.fee).groupby(level="i").sum(),
            fill_value=0,
        )
        .cumsum()
    )
    casherr = max(casherr, err(aggregate, daily.cash))
    receivable = (
        action("entitlement", pair)
        .reindex(sleeves.index, fill_value=0)
        .sub(paid)
        .groupby(level="p")
        .cumsum()
    )
    claimerr = err(receivable, sleeves.receivable)
    t = shares.reset_index()
    last = daily.index.max()
    mark = np.where(t.i == last, market.op[t.i, t.j], market.cl[t.i, t.j])
    assert np.isfinite(mark).all()
    values = t.assign(value=(t.shares + t.pending) * mark).groupby(pair).value.sum()
    valerr = max(
        err(values, sleeves.stock_value),
        err(values.groupby(level="i").sum(), daily.stock_value),
    )
    naverr = err(daily.cash + daily.stock_value + daily.receivable, daily.nav)
    assert sherr == 0 and max(fee_err, casherr, claimerr, valerr, naverr) < 0.005
    return dict(
        zip(("capital", "spec", "clock", "phase", "segment", "variant"), task)
    ) | dict(
        days=len(daily),
        share_error=sherr,
        cash_error=casherr,
        receivable_error=claimerr,
        stock_error=valerr,
        nav_error=naverr,
        fee_error=fee_err,
        min_sleeve_cash=sleeves.cash.min(),
    )


def checks():
    old = EP49 / "execution_r1/results/arms"
    rows = []
    for cap, spec, clock, name in [
        (2000000, "C2_sub", "raw_open", "C2_sub"),
        (2000000, "C2_sub", "sealed_pclose", "C2_sealed"),
        (5000000, "C5_legacy45_sub", "sealed_pclose", "C5_sealed"),
        (5000000, "C5_legacy45_sub", "raw_open", "C5_sub"),
        (5000000, "C5_legacy45_nosub", "raw_open", "C5_raw"),
    ]:
        for seg in (1, 2):
            path = directory((cap, spec, clock, 0, seg, "base"))
            other = old / name / str(cap) / "base/0" / str(seg)
            cols = [
                "nav",
                "cash",
                "receivable",
                "stock_value",
                "plan",
                "matched",
                "fee",
            ]
            a = pd.read_parquet(path / "daily.parquet").set_index(["i", "date"])[cols]
            b = pd.read_parquet(other / "daily.parquet").set_index(["i", "date"])[cols]
            pd.testing.assert_frame_equal(a, b, rtol=0, atol=1e-7)
            maximum = float((a - b).abs().max().max())
            a = (
                pd.read_parquet(path / "orders.parquet")
                .set_index(["i", "j"])
                .external.sort_index()
            )
            b = (
                pd.read_parquet(other / "orders.parquet")
                .set_index(["i", "j"])
                .external.sort_index()
            )
            pd.testing.assert_series_equal(a, b, check_dtype=False, check_exact=True)
            rows.append(
                dict(
                    capital=cap,
                    spec=spec,
                    clock=clock,
                    parent=name,
                    segment=seg,
                    days={1: 1001, 2: 391}[seg],
                    max_daily_error=maximum,
                    max_share_error=0,
                )
            )
    pd.DataFrame(rows).to_csv(OUT / "EP49_parity.csv", index=False)
    coverage = []
    for task in matrix():
        cap, spec, clock, phase, seg, variant = task
        if (
            spec != ("C2_sub" if cap == 2000000 else "C5_scaled_nosub")
            or clock != "D_close"
            or variant != "base"
        ):
            continue
        coverage.append(
            pd.read_parquet(directory(task) / "coverage.parquet").assign(
                capital=cap, phase=phase, segment=seg
            )
        )
    path = OUT / "F0_daily_scenario_coverage.parquet"
    pd.concat(coverage, ignore_index=True).to_parquet(path, index=False)
    keys = verify.required_intraday_keys(path)
    pd.DataFrame(
        [(i, j, *v) for (i, j), v in sorted(keys.items())],
        columns="i j date instrument".split(),
    ).to_parquet(OUT / "F0_daily_scenario_keys.parquet", index=False)


if __name__ == "__main__":
    from environment50 import parent

    market = load_market()
    market_dates = parent.DAYS.strftime("%Y-%m-%d").to_numpy()
    with mp.get_context("fork").Pool(10) as pool:
        rows = pool.map(audit, matrix())
    pd.DataFrame(rows).to_csv(OUT / "accounting_audit.csv", index=False)
    checks()

"""Dated risk measures and pre-specified paired comparisons."""

from engine51 import *
from grid51 import ledger
from statistics50f import full_index, bootstrap_weights, MONTHS
from functools import lru_cache


@lru_cache(maxsize=1)
def benchmark():
    return full_index()


def account(key):
    d = ledger(key, "daily").set_index("i")
    s = ledger(key, "sleeves")
    params = json.loads((OUT / key / "receipt.json").read_text())["params"]
    rs = params.get("rs", 5)
    s["legnav"] = s.cash + s.receivable + s.stock_value + s.earmark
    for leg, mask in [("h5", s.p >= rs), ("ridge", s.p < rs)]:
        g = s[mask].groupby("i")
        d[leg + "_nav"] = g.legnav.sum()
        d[leg + "_stock"] = g.stock_value.sum()
    d["reserve_nav"] = params.get("reserve", 0)
    c = ledger(key, "corridor").set_index("i")
    d = d.join(c, validate="one_to_one").reset_index()
    return d.set_index(pd.to_datetime(d.pop("date")))


def measures(key):
    d = account(key)
    z = d.iloc[:-1]
    bench = benchmark().reindex(z.index)
    assert len(z) == 1390 and bench.notna().all()
    active = z.nav.pct_change().sub(bench.pct_change()).dropna()
    assert len(active) == 1389
    absolute = full_absolute_mdd(CAP, z.nav, d.index[-1], d.nav.iloc[-1])
    rel = path_drawdown(z.nav / bench)
    o = ledger(key, "orders")
    b = o[o.clock == "buy_close"]
    missing = (b.plan - b.submitted.fillna(0)).clip(lower=0)
    h5 = z.h5_nav / z.nav
    v = dict(
        net=d.nav.iloc[-1] / CAP - 1,
        last_close_net=z.nav.iloc[-1] / CAP - 1,
        benchmark_close_net=bench.iloc[-1] / benchmark().loc[: z.index[0]].iloc[-2] - 1,
        IR=np.sqrt(252) * active.mean() / active.std() if active.std() > 0 else np.nan,
        fill=d.matched.sum() / d.plan.sum(),
        fees=d.fee.sum(),
        min_commission_count=d.min_triggers.sum(),
        trades=d.trades.sum(),
        min_commission_rate=d.min_triggers.sum() / d.trades.sum(),
        planned_buys=len(b),
        zero_submitted_buy_orders=(b.submitted.fillna(0) == 0).sum(),
        unsubmitted_buy_CNY=(missing * b.reference).sum(),
        unfilled_submitted_shares=(b.submitted.fillna(0) - b.filled)
        .clip(lower=0)
        .sum(),
        mean_cash=(z.cash / z.nav).mean(),
        mean_stock=(z.stock_value / z.nav).mean(),
        h5_weight_min=h5.min(),
        h5_weight_mean=h5.mean(),
        h5_weight_max=h5.max(),
        h5_above_50_days=(h5 > 0.5).sum(),
        h5_stock_to_fund=(z.h5_stock / z.nav).mean(),
        h5_stock_to_leg=(z.h5_stock / z.h5_nav.replace(0, np.nan)).mean(),
        triggers=z.trigger.sum(),
        outside_days=z.outside.sum(),
        withheld_days=d.withheld_cents.gt(0).sum(),
        withheld_CNY=d.withheld_cents.sum() / 100,
    )
    flows = ledger(key, "flows")
    hflows = flows.loc[flows.p >= 5]
    hb = hflows[hflows.shares > 0]
    v.update(
        h5_buy_sleeve_fills=len(hb),
        h5_buy_sessions=hb.i.nunique(),
        h5_buy_CNY=(hb.shares * hb.price).sum(),
        h5_allocated_fees=hflows.fee.sum(),
        h5_zero_stock_closes=int((z.h5_stock == 0).sum()),
        min_commission_paid_CNY=5 * d.min_triggers.sum(),
    )
    v["excess_close"] = v["last_close_net"] - v["benchmark_close_net"]
    for name, dd in [
        ("full", absolute),
        ("relative", rel),
        ("seg1", path_drawdown(z.nav.loc[:"2025-02-28"])),
        ("seg2", path_drawdown(z.nav.loc["2025-03-03":])),
    ]:
        for col, val in dd._asdict().items():
            v[name + "_" + col] = val
    prev_nav = CAP
    prev_bench = benchmark().loc[: z.index[0]].iloc[-2]
    for yr, g in z.groupby(z.index.year):
        v[f"net_{yr}"] = g.nav.iloc[-1] / prev_nav - 1
        v[f"excess_{yr}"] = v[f"net_{yr}"] - (bench.loc[g.index[-1]] / prev_bench - 1)
        prev_nav = g.nav.iloc[-1]
        prev_bench = bench.loc[g.index[-1]]
    return v


def paired(include_frequency=False):
    rows, months = [], []
    for ph in (0, 1):
        names = {
            policy: gridkey(
                band.GridArm(ph, 30, policy, None if policy == "drift" else 5)
            )
            for policy in ["adaptive", "fixed", "drift"]
        }
        if include_frequency:
            names["frequency"] = f"frequency/p{ph}"
        nav = pd.concat({n: account(k).nav.iloc[:-1] for n, k in names.items()}, axis=1)
        m = nav.groupby(nav.index.to_period("M")).last().pct_change().loc[MONTHS]
        active = (
            nav.pct_change()
            .sub(benchmark().reindex(nav.index).pct_change(), axis=0)
            .iloc[1:]
        )
        aa = active.loc[active.index.to_period("M").isin(MONTHS)]
        assert len(aa) == 1373
        g = aa.groupby(aa.index.to_period("M"))
        for left, right in [
            ("adaptive", "fixed"),
            ("adaptive", "drift"),
            ("fixed", "drift"),
        ] + ([("adaptive", "frequency")] if include_frequency else []):
            v = 10000 * (m[left] - m[right])
            row = dict(
                phase=ph,
                left=left,
                right=right,
                bp_month=v.mean(),
                months=len(v),
                delta_ir=np.sqrt(252)
                * (
                    aa[left].mean() / aa[left].std()
                    - aa[right].mean() / aa[right].std()
                ),
            )
            for label, lens in [("full", [68]), ("split", [49, 19])]:
                w = bootstrap_weights(lens)
                row[label + "_lo"], row[label + "_hi"] = np.quantile(
                    w @ v, [0.025, 0.975]
                )
                weights = w * 68
                n = (weights @ g.size().to_numpy())[:, None]
                sums = weights @ g.sum().to_numpy()
                squares = (
                    weights
                    @ aa.pow(2).groupby(aa.index.to_period("M")).sum().to_numpy()
                )
                ir = (
                    np.sqrt(252) * sums / n / np.sqrt((squares - sums**2 / n) / (n - 1))
                )
                row[label + "_ir_lo"], row[label + "_ir_hi"] = np.quantile(
                    ir[:, aa.columns.get_loc(left)] - ir[:, aa.columns.get_loc(right)],
                    [0.025, 0.975],
                )
            for count in (3, 6):
                omitted = v.nlargest(count).index
                row[f"drop{count}_bp"] = v.drop(omitted).mean()
                row[f"drop{count}_months"] = " ".join(map(str, omitted))
            rows.append(row)
            months.extend(
                dict(phase=ph, left=left, right=right, month=str(mo), bp_month=value)
                for mo, value in v.items()
            )
    pd.DataFrame(rows).to_csv(OUT / "paired_contrasts.csv", index=False)
    pd.DataFrame(months).to_csv(OUT / "paired_months.csv", index=False)


if __name__ == "__main__":
    paired((OUT / "frequency/p1/receipt.json").exists())

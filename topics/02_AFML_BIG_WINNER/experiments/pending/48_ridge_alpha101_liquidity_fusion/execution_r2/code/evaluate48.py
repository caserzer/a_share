"""Paired inference, independently reconciled capacity and the registered decision."""

import json
import numpy as np
import pandas as pd
from account48 import RESULT, DAYS, Market
from f0 import E46
import sys

sys.path.insert(0, str(E46 / "followup_v2/code"))
from base import contrasts, monthly, full_index
from registration_contract import capacity_5m

CAP = 20000000
PAIRS = [
    ("B", "M2"),
    ("B", "A"),
    ("B", "B_lin"),
    ("B_unfilt", "B_lin"),
    ("B", "B_unfilt"),
    ("B_exit5", "B_unfilt"),
    ("B", "B_exit5"),
    ("M2_liq", "M2"),
    ("B", "H5_T10"),
]


def relative_mdd(nav, bench):
    r = nav / bench
    return (r / r.cummax() - 1).min()


def period_metrics(g):
    active = g.active.dropna()
    return dict(
        active_IR=active.mean() / active.std() * np.sqrt(252),
        TE=active.std() * np.sqrt(252),
        beta=g.account.cov(g.benchmark) / g.benchmark.var(),
    )


def paired_risk(daily, months, arm, ref):
    rng = np.random.default_rng(4601)
    periods = []
    draws = []

    def calc(v):
        x, y, xx, yy, n = v.T
        sx = np.sqrt((xx - x * x / n) / (n - 1))
        sy = np.sqrt((yy - y * y / n) / (n - 1))
        return (np.sqrt(252) * (x / n / sx - y / n / sy), np.sqrt(252) * (sx - sy))

    for seg, g in daily[daily.arm.isin([arm, ref])].groupby("segment"):
        raw = g.pivot(index="date", columns="arm", values="active").dropna()
        r = pd.DataFrame(
            dict(x=raw[arm], y=raw[ref], xx=raw[arm] ** 2, yy=raw[ref] ** 2, n=1)
        )
        ids = months[(months.segment == seg) & (months.arm == arm)].month
        t = (
            r.groupby(r.index.to_period("M"))
            .sum()
            .loc[pd.PeriodIndex(ids, freq="M")]
            .to_numpy()
        )
        n = len(t)
        ix = (
            rng.integers(n - 2, size=(10000, (n + 2) // 3))[:, :, None] + np.arange(3)
        ).reshape(10000, -1)[:, :n]
        periods.append(t.sum(axis=0))
        draws.append(t[ix].sum(axis=1))
    rows = []
    for stage, p, dw in [
        ("all", sum(periods), sum(draws)),
        ("seg1", periods[0], draws[0]),
        ("seg2", periods[1], draws[1]),
    ]:
        for metric, est, boot in zip(["active_IR", "TE"], calc(p[None, :]), calc(dw)):
            lo, hi = np.quantile(boot, [0.025, 0.975])
            rows.append((arm, ref, stage, metric, int(p[-1]), est[0], lo, hi))
    return rows


def run():
    m = Market("300")
    bench = full_index()
    books = []
    months = []
    series = []
    annual = []
    risk = []
    for s in sorted((RESULT / "books").glob("*/*/*/status.json")):
        info = json.loads(s.read_text())
        p = s.parent
        arm, cap, seg = info["arm"], info["capital"], info["segment"]
        assert info["status"] == "complete" and info["days"] == info["expected"], info

        def read(name):
            return pd.read_parquet(p / (name + ".parquet"))

        d = read("daily").set_index("i")
        o = read("orders")
        at = read("allocations")
        ac = read("actions")
        tags = dict(arm=arm, capital=cap, segment=seg)
        at = at.assign(can_buy=m.buy[at.i, at.j], can_sell=m.sell[at.i, at.j])

        def directed(v):
            return np.maximum(0, v) * at.can_buy + np.minimum(0, v) * at.can_sell

        at["tradable_shares"] = directed(at.plan)
        at["after_shares"] = directed(at.after_cash)
        stages = at.groupby(["i", "j"]).agg(
            plan_shares=("plan", "sum"),
            tradable_shares=("tradable_shares", "sum"),
            cash_shares=("after_shares", "sum"),
            allocated_ext=("external", "sum"),
            phase_fee=("fee", "sum"),
        )
        od = o.set_index(["i", "j"]).join(stages).fillna({c: 0 for c in stages})
        np.testing.assert_allclose(od.external, od.allocated_ext, atol=1e-8, rtol=0)
        np.testing.assert_allclose(
            od.phase_fee, od.commission + od.transfer + od.stamp, atol=1e-8, rtol=0
        )
        side = np.sign(od.plan_shares)
        planned = od.plan_shares.abs() * od.price
        trad = np.minimum(planned, (od.tradable_shares * od.price * side).clip(lower=0))
        cash = np.minimum(trad, (od.cash_shares * od.price * side).clip(lower=0))
        matched = np.minimum(trad, (od.external * od.price * side).clip(lower=0))
        for x, y in [
            (planned, od.plan),
            (trad, od.tradable),
            (cash, od.after_cash),
            (matched, od.matched),
        ]:
            np.testing.assert_allclose(x, y, atol=1e-6, rtol=0)
        od["actual_lot_residual_cny"] = (od.cash_shares - od.external).abs() * od.price
        od.reset_index().to_parquet(
            p / "order_stages.parquet", index=False, compression="zstd"
        )
        paid = (
            ac[ac.kind == "cash_payment"]
            .groupby("i")
            .amount.sum()
            .reindex(d.index, fill_value=0)
        )
        f = (
            (od.external * od.price + od.phase_fee)
            .groupby("i")
            .sum()
            .reindex(d.index, fill_value=0)
        )
        cash_error = (cap + (paid - f).cumsum() - d.cash).abs().max()
        nav_error = (d.nav - d.cash - d.stock_value - d.receivable).abs().max()
        assert max(cash_error, nav_error) < 0.005
        # Independently roll custody and pending share credits, then reprice the portfolio.
        share_events = ac[
            ac.kind.isin(["conversion_out", "conversion_in", "share_entitlement"])
        ][["i", "j", "amount"]].rename(columns={"amount": "shares"})
        flows = at.groupby(["i", "j"]).flow.sum().rename("shares").reset_index()
        movement = (
            pd.concat([flows, share_events])
            .pivot_table(
                index="i", columns="j", values="shares", aggfunc="sum", fill_value=0
            )
            .reindex(d.index, fill_value=0)
            .cumsum()
        )
        assert movement.min().min() >= 0
        ids = movement.columns.to_numpy(int)
        idx = movement.index.to_numpy(int)
        prices = m.cl[np.ix_(idx, ids)].copy()
        prices[-1] = m.op[idx[-1], ids]
        arr = movement.to_numpy()
        assert np.isfinite(prices[arr != 0]).all()
        shares_error = np.max(abs(np.nansum(arr * prices, axis=1) - d.stock_value))
        assert shares_error < 0.005, (info, shares_error)
        earned = (
            ac[ac.kind == "cash_entitlement"]
            .groupby("i")
            .amount.sum()
            .reindex(d.index, fill_value=0)
        )
        claim_error = ((earned - paid).cumsum() - d.receivable).abs().max()
        assert claim_error < 0.005
        unpriced = int(d.unpriced.sum())
        ratios = [
            d.matched.sum() / d[c].sum() if d[c].sum() > 0 and not unpriced else np.nan
            for c in ["plan", "tradable"]
        ]
        books.append(
            dict(
                **tags,
                days=len(d),
                end_nav=d.nav.iloc[-1],
                net=d.nav.iloc[-1] / cap - 1,
                total=ratios[0],
                tradable_rate=ratios[1],
                unpriced=unpriced,
                plan=d.plan.sum(),
                tradable=d.tradable.sum(),
                matched=d.matched.sum(),
                blocked=(d.plan - d.tradable).sum(),
                cash_trim=d.cash_trim.sum(),
                lot_signed=d.lot_difference.sum(),
                actual_lot_residual=od.actual_lot_residual_cny.sum(),
                off_plan=d.off_plan.sum(),
                fees=d.fee.sum(),
                min_rate=d.min_triggers.sum() / d.trades.sum(),
                mean_cash=(d.cash / d.nav).mean(),
                holdings=d.positions.mean(),
                cash_error=cash_error,
                nav_error=nav_error,
                stock_error=shares_error,
                receivable_error=claim_error,
            )
        )
        d.index = pd.to_datetime(d.date)
        strict = d.iloc[:-1].copy()
        strict["crossed"] = 0
        mo = monthly(strict, DAYS).reset_index().assign(**tags)
        months.append(mo)
        idx = bench.reindex(strict.index)
        assert idx.notna().all()
        account = strict.nav.pct_change()
        benchmark = idx.pct_change()
        ex = account - benchmark
        t = pd.DataFrame(
            dict(
                nav=strict.nav,
                account=account,
                benchmark=benchmark,
                active=ex,
                index=idx,
            )
        )
        t["beta60_prior"] = account.rolling(60).cov(benchmark).shift(
            1
        ) / benchmark.rolling(60).var().shift(1)
        series.append(t.rename_axis("date").reset_index().assign(**tags))
        risk.append(
            dict(
                **tags, **period_metrics(t), relative_MDD=relative_mdd(strict.nav, idx)
            )
        )
        for year, part in t.groupby(t.index.year):
            rr = part.account.copy()
            if pd.isna(rr.iloc[0]):
                rr.iloc[0] = part.nav.iloc[0] / cap - 1
            nav = np.r_[1, (1 + rr).cumprod()]
            dates = part.dropna(subset=["account", "benchmark"])
            annual.append(
                dict(
                    **tags,
                    year=year,
                    first=part.index[0],
                    last=part.index[-1],
                    net=nav[-1] - 1,
                    MDD=min(nav / np.maximum.accumulate(nav) - 1),
                    comparable_account=(1 + dates.account).prod() - 1,
                    benchmark=(1 + dates.benchmark).prod() - 1,
                    comparable_excess=(1 + dates.account).prod()
                    - (1 + dates.benchmark).prod(),
                )
            )
    summary = pd.DataFrame(books)
    assert (
        len(summary) == 58
        and not summary.duplicated(["arm", "capital", "segment"]).any()
    )
    summary.to_csv(RESULT / "accounts.csv", index=False)
    mo = pd.concat(months)
    mo.to_csv(RESULT / "months.csv", index=False)
    daily = pd.concat(series)
    daily.to_parquet(RESULT / "risk_daily.parquet", index=False)
    pd.DataFrame(annual).to_csv(RESULT / "annual.csv", index=False)
    r = pd.DataFrame(risk)
    for (arm, capital), g in daily.groupby(["arm", "capital"]):
        risk.append(
            dict(
                arm=arm,
                capital=capital,
                segment="all",
                **period_metrics(g),
                relative_MDD=r[
                    (r.arm == arm) & (r.capital == capital)
                ].relative_MDD.min(),
            )
        )
    rr = pd.DataFrame(risk)
    rr.to_csv(RESULT / "risk.csv", index=False)
    pairs = []
    raw_pairs = []
    boot = []
    for cap, gr in mo.groupby("capital"):
        plans = set([("B", "M2"), ("B", "A"), ("M2_liq", "M2")])
        if cap == CAP:
            plans.update(PAIRS)
        if cap in (5000000, CAP):
            plans.update(
                [
                    ("S1_low_only", "B"),
                    ("S1_adv_two_thirds", "B"),
                    ("M2_liq_strict_top10_cash", "M2_liq"),
                ]
            )
        wide = gr.pivot(index=["segment", "month"], columns="arm", values="net")
        for arm, ref in sorted(plans):
            dif = (
                (wide[arm] - wide[ref])
                .dropna()
                .rename("delta")
                .reset_index()
                .rename(columns={"segment": "stage"})
            )
            assert list(dif.stage.value_counts().sort_index()) == [49, 18]
            raw_pairs.append(dif.assign(arm=arm, reference=ref, capital=cap))
            dif["stage"] = "seg" + dif.stage.astype(str)
            pairs.extend(
                dict(**v, capital=cap) for v in contrasts(arm + "-" + ref, dif)
            )
            if cap == CAP:
                boot.extend(paired_risk(daily[daily.capital == cap], gr, arm, ref))
    cs = pd.DataFrame(pairs)
    cs.to_csv(RESULT / "comparisons.csv", index=False)
    pd.concat(raw_pairs).to_csv(RESULT / "paired_months.csv", index=False)
    pd.DataFrame(
        boot, columns="arm reference stage metric days delta lower upper".split()
    ).to_csv(RESULT / "risk_intervals.csv", index=False)
    c1 = summary[summary.arm.isin(["A", "B", "B_lin", "M2", "M2_liq"])]
    mins = []
    for arm, g in c1.groupby("arm"):
        for basis in ["total", "tradable_rate"]:
            passing = [
                cap
                for cap, v in g.groupby("capital")
                if len(v) == 2 and (v[basis] >= 0.9).all()
            ]
            mins.append((arm, basis, min(passing) if passing else None))
    pd.DataFrame(mins, columns=["arm", "basis", "min_passing_CNY"]).to_csv(
        RESULT / "capacity.csv", index=False
    )

    def rates(arm):
        x = c1[(c1.arm == arm) & (c1.capital == 5000000)].sort_values("segment")
        return x.total.to_list()

    c = cs[(cs.stage == "all") & (cs.capital == CAP)].set_index("comparison")
    risk_all = rr[(rr.segment == "all") & (rr.capital == CAP)].set_index("arm")
    core = c1[(c1.capital == CAP) & (c1.arm.isin(["B", "A", "B_lin", "M2"]))]
    gates = dict(
        complete_and_filled=bool(len(core) == 8 and (core.total >= 0.90).all()),
        improves_linear=bool((c.loc["B-B_lin", ["bp", "lower", "drop3"]] > 0).all()),
        diversification=bool(
            risk_all.loc["B", "active_IR"]
            > risk_all.loc[["A", "H5_T10"], "active_IR"].max()
            and risk_all.loc["B", "TE"] < risk_all.loc[["A", "H5_T10"], "TE"].min()
            and risk_all.loc["B", "relative_MDD"] > risk_all.loc["A", "relative_MDD"]
        ),
        relative_net=bool(
            c.loc["B-M2", "bp"] >= 0
            and c.loc["B-M2", "lower"] > -5
            and c.loc["B-A", "bp"] >= 0
        ),
        gate_direction=bool(c.loc["B-B_unfilt", "bp"] > 0),
    )
    result = "not_nominated"
    if all(gates.values()):
        result = (
            "strict_superiority"
            if (c.loc["B-M2", ["lower", "drop3"]] > 0).all()
            else "noninferior"
        )
    (RESULT / "decision.json").write_text(
        json.dumps(
            dict(
                gates=gates,
                historical=result,
                forward="not_started",
                capacity_5m=capacity_5m(rates("B"), rates("M2")),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()

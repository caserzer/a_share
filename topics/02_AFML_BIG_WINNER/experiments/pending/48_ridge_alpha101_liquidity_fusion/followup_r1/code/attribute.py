"""Risk-day attribution, coverage and security concentration, with independent physical valuation."""

from collections import defaultdict
import multiprocessing as mp
from common48f import *
from panel import STYLES

COMP = [
    "cash",
    "market_beta",
    "industry",
    "style",
    "selection",
    "intraday",
    "unattributed",
    "replication",
    "custody",
    "fees",
]
FIN = {"银行", "非银金融"}


def audit(task):
    arm, seg = task
    src = book(arm, CAP, seg)
    rel = Path("books") / arm / str(CAP) / str(seg)
    d = pd.read_parquet(src / "daily.parquet").set_index("i")
    h = (
        pd.read_parquet(OUT / rel / "holdings.parquet")
        .groupby(["i", "j"])[["shares", "pending", "stock_value"]]
        .sum()
        .reset_index()
    )
    qty = (
        h.assign(q=h.shares + h.pending)
        .pivot(index="i", columns="j", values="q")
        .reindex(index=d.index, columns=range(len(m.symbols)))
        .fillna(0)
        .to_numpy()
    )
    a = pd.read_parquet(src / "actions.parquet")
    orders = pd.read_parquet(src / "orders.parquet")
    security = pd.read_parquet(OUT / rel / "security_pnl.parquet")
    security["fee_value"] = security.fee
    bysec = {i: g.set_index("j") for i, g in security.groupby("i")}
    byaction = {i: g for i, g in a.groupby("i")}
    byorder = {i: g for i, g in orders.groupby("i")}
    rr = risk(d.reset_index()).set_index("i")
    dates = months[(months.arm == arm) & (months.stage == seg)].month
    detail = []
    gaps = []
    sectors = []
    stocks = []
    missing = []
    coverage = []
    weights = pd.DataFrame()
    for k, i in enumerate(d.index[1:-1], start=1):
        t = panel_days[i]
        j = t.j.to_numpy()
        prev = d.nav.iloc[k - 1]
        p = qty[k - 1].copy()
        rb = rr.at[i, "benchmark"]
        old = float(d.stock_value.iloc[k - 1])
        payout = 0.0
        prior_cny = np.zeros_like(p)
        ix = np.flatnonzero(p)
        prior_cny[ix] = p[ix] * m.cl[i - 1, ix]
        assert not set(ix) - set(j)
        if i in byaction:
            for event in byaction[i].itertuples():
                if event.kind in [
                    "conversion_in",
                    "conversion_out",
                    "share_entitlement",
                ]:
                    p[event.j] += event.amount
                if event.kind == "cash_entitlement":
                    payout += event.amount
        js = np.flatnonzero(p)
        static = (p[js] @ m.cl[i, js] + payout - old) / prev
        od = byorder.get(i, orders.iloc[:0])
        tr = od[od.external != 0]
        intraday = (tr.external * (m.cl[i, tr.j.to_numpy(int)] - tr.price)).sum() / prev
        fee = od[["commission", "transfer", "stamp"]].to_numpy().sum()
        assert abs(fee - d.at[i, "fee"]) < 0.005
        active = (d.at[i, "gross_pnl"] - d.at[i, "fee"]) / prev - rb
        assert (
            abs(active - rr.at[i, "active"]) < 1e-12
            and abs((static + intraday) - d.at[i, "gross_pnl"] / prev) < 1e-10
        )
        stock = bysec.get(i, security.iloc[:0].set_index("j")).copy()
        stock["excess_cny"] = stock.pnl - stock.prior_value * rb
        stock["trade_pnl"] = stock.trade_pnl
        ri = t.set_index("j").security_return
        stock["ri"] = ri.reindex(stock.index)
        pool = t[t.in_pool].security_return
        stock["pool_return"] = pool.mean() if pool.notna().all() else np.nan
        stock["pool_missing"] = pool.isna().sum()
        stock["month"] = str(DAYS[i].to_period("M"))
        stocks.append(stock.reset_index())
        held = prior_cny[j]
        pw = held / prev
        xx = t[[c + "_rank" for c in STYLES]].to_numpy()
        beta = t.beta.to_numpy()
        industry = t.sw_l1.to_numpy()
        sec_ok = industry != ""
        style_ok = np.isfinite(xx).all(1) & np.isfinite(beta)
        ret = t.security_return.to_numpy()
        fw = t.free_cap.where(t.in_pool & t.free_cap.gt(0), 0).fillna(0).to_numpy()
        for ix in np.flatnonzero(
            ((held > 0) | t.in_index.to_numpy()) & ~(sec_ok & style_ok)
        ):
            missing.append(
                (
                    arm,
                    seg,
                    i,
                    "exposures",
                    t.instrument.iloc[ix],
                    "missing_sector_or_style",
                    held[ix],
                    t.w_bench.iloc[ix],
                )
            )
        for method, col in [("monthly_drift", "w_bench"), ("free_cap", "w_free")]:
            w = t[col].to_numpy()
            gap = ""
            if not np.isfinite(w).all():
                gap = (
                    t.primary_gap.iloc[0]
                    if method == "monthly_drift"
                    else "missing_free_float_cap"
                )
            cover = dict(
                arm=arm,
                segment=seg,
                i=i,
                date=d.at[i, "date"],
                method=method,
                held_cny=held.sum(),
                sector_held_cny=held[sec_ok].sum(),
                style_held_cny=held[style_ok].sum(),
                joint_held_cny=held[sec_ok & style_ok].sum(),
                sector_index_weight=w[sec_ok].sum() if not gap else np.nan,
                style_index_weight=w[style_ok].sum() if not gap else np.nan,
                replicated_return=np.dot(w[w > 0], ret[w > 0]) if not gap else np.nan,
                official_return=rb,
                weight_unavailable=bool(gap),
            )
            coverage.append(cover)
            miss = (
                (held > 0) | (w > 0) | ((~np.isfinite(w)) & t.in_index.to_numpy())
            ) & ~np.isfinite(ret)
            if np.any(miss):
                for ix in np.flatnonzero(miss):
                    missing.append(
                        (
                            arm,
                            seg,
                            i,
                            method,
                            t.instrument.iloc[ix],
                            "missing_total_return",
                            held[ix],
                            w[ix],
                        )
                    )
                gap = (gap + ";" if gap else "") + "missing_total_return"
            if gap and not np.isfinite(w).all():
                # Membership and at-risk CNY are recorded, true missing benchmark weights stay null.
                for ix in np.flatnonzero(t.in_index.to_numpy() | (held > 0)):
                    missing.append(
                        (
                            arm,
                            seg,
                            i,
                            method,
                            t.instrument.iloc[ix],
                            "missing_weight_vector",
                            held[ix],
                            np.nan,
                        )
                    )
            if not gap:
                try:
                    out = decompose_daily_active_return(
                        gross_portfolio_return=d.at[i, "gross_pnl"] / prev,
                        static_custody_return=static,
                        intraday_trade_contribution=intraday,
                        fee_rate_of_prev_nav=fee / prev,
                        benchmark_return=rb,
                        portfolio_weights_prev=pw,
                        benchmark_weights_prev=w,
                        security_returns=ret,
                        security_betas_prev=beta,
                        sectors_prev=industry,
                        style_ranks_prev=xx,
                        regression_weights_prev=fw,
                    )
                except ValueError as err:
                    if "not identifiable" not in str(err):
                        raise
                    gap = "style_rank_deficient"
            if gap:
                gaps.append(
                    (
                        arm,
                        seg,
                        i,
                        d.at[i, "date"],
                        method,
                        gap,
                        active,
                        held.sum(),
                        held[miss].sum(),
                        w[miss].sum() if np.isfinite(w).all() else np.nan,
                    )
                )
                continue
            sect = out.sector_contributions
            row = [
                out.cash_drag,
                out.beta_departure,
                sum(sect.values()),
                out.within_sector_style,
                out.idiosyncratic_selection,
                out.intraday_rebalance,
                out.uncovered,
                out.benchmark_replication,
                out.custody_valuation,
                out.realized_fee_drag,
            ]
            assert abs(sum(row) - active) < 1e-10
            detail.append(
                (
                    arm,
                    seg,
                    i,
                    d.at[i, "date"],
                    method,
                    prev,
                    active,
                    rb,
                    out.closure_error,
                    *row,
                )
            )
            fees_by_j = od.set_index("j")[["commission", "stamp", "transfer"]].sum(
                axis=1
            )
            for g in set(industry):
                mask = industry == g
                cluster = (
                    "Financials"
                    if g in FIN
                    else "Healthcare"
                    if g == "医药生物"
                    else "TMT"
                    if g in ["电子", "计算机", "通信", "传媒"]
                    else "Cyclical_Consumer_Other"
                    if g
                    else "UNKNOWN"
                )
                sectors.append(
                    (
                        arm,
                        seg,
                        i,
                        d.at[i, "date"],
                        method,
                        g,
                        cluster,
                        pw[mask].sum(),
                        w[mask].sum(),
                        pw[mask].sum() - pw.sum() * w[mask].sum(),
                        sect.get(g, 0.0),
                        fees_by_j.reindex(j[mask], fill_value=0).sum(),
                    )
                )
    name = arm + "_" + str(seg) + ".parquet"
    for out, data, cols in [
        (
            "daily",
            detail,
            "arm segment i date method prior_nav active benchmark closure "
            + " ".join(COMP),
        ),
        (
            "unexplained",
            gaps,
            "arm segment i date method reason active held_cny missing_return_held_cny missing_return_weight",
        ),
        (
            "sector",
            sectors,
            "arm segment i date method industry cluster portfolio_weight bench_weight equity_scaled_active allocation fee_cny",
        ),
        (
            "missing_security_days",
            missing,
            "arm segment i method instrument reason held_cny index_weight",
        ),
    ]:
        save(pd.DataFrame(data, columns=cols.split()), "P1_1/" + out + "/" + name)
    save(pd.DataFrame(coverage), "F0_data/coverage_by_book/" + name)
    save(pd.concat(stocks).query("month in @dates"), "P1_3/security_days/" + name)


def summaries():
    def read(folder):
        return pd.concat(
            [pd.read_parquet(f) for f in sorted((OUT / folder).glob("*.parquet"))],
            ignore_index=True,
        )

    x = read("P1_1/daily")
    x["month"] = x.date.str[:7]
    full = pd.read_parquet(OUT / "risk_daily.parquet")
    full = full[full.arm.isin(ARMS)]
    mo = months[months.arm.isin(ARMS)][["arm", "stage", "month"]].rename(
        columns={"stage": "segment"}
    )
    gaps = read("P1_1/unexplained")
    coverage = read("F0_data/coverage_by_book")
    cover = []
    summary = []
    sectors_all = read("P1_1/sector")
    for (a, method), v in x.groupby(["arm", "method"]):
        selected = v.merge(mo[mo.arm == a], validate="m:1")
        periods = [
            ("full", v),
            ("67_months", selected),
            ("exclude_2021_12", selected[selected.month != "2021-12"]),
            *[("segment_" + str(s), g) for s, g in v.groupby("segment")],
            *[("year_" + y, g) for y, g in v.groupby(v.date.str[:4])],
            *list(selected.groupby("month")),
        ]
        for label, g in periods:
            rr = g.active.to_numpy()
            n = len(g)
            te = g.active.std() * np.sqrt(252)
            # Resample groups of three consecutive calendar months within each segment.
            draws = None
            weights = []
            rng = np.random.default_rng(4601)
            for s, sub in g.groupby("segment"):
                grid = pd.period_range(sub.month.min(), sub.month.max(), freq="M")
                if len(grid) < 3:
                    weights = []
                    break
                ix = rng.integers(len(grid) - 2, size=(10000, (len(grid) + 2) // 3))
                ix = (ix[:, :, None] + np.arange(3)).reshape(10000, -1)[:, : len(grid)]
                f = sub[COMP].copy()
                f["n"] = 1
                f["act"] = sub.active
                f["sq"] = sub.active**2
                for c in COMP:
                    f[c + "_cross"] = f[c] * sub.active
                data = (
                    f.groupby(pd.PeriodIndex(sub.month, freq="M"))
                    .sum()
                    .reindex(grid, fill_value=0)
                    .to_numpy()
                )
                # Multiplicity representation avoids a large draws × months × components tensor.
                mult = np.column_stack([(ix == j).sum(1) for j in range(len(grid))])
                weights.append(mult @ data)
            if weights:
                draws = sum(weights)
                k = len(COMP)
                dn = draws[:, k]
                bm = draws[:, k + 1] / dn
                var = (draws[:, k + 2] - dn * bm**2) / (dn - 1)
                means = draws[:, :k] / dn[:, None]
                with np.errstate(divide="ignore", invalid="ignore"):
                    irb = means * np.sqrt(252) / np.sqrt(var[:, None])
                    vb = (draws[:, k + 3 :] - dn[:, None] * means * bm[:, None]) / (
                        (dn - 1) * var
                    )[:, None]
                ci = [
                    np.nanquantile(z, [0.025, 0.975], axis=0)
                    for z in [means * 252, irb, vb]
                ]
            for j, c in enumerate(COMP):
                row = dict(
                    arm=a,
                    method=method,
                    period=label,
                    days=n,
                    component=c,
                    annual=g[c].mean() * 252,
                    IR=g[c].mean() * 252 / te,
                    variance_share=g[c].cov(g.active) / g.active.var(),
                    benchmark_ann=g.benchmark.mean() * 252,
                )
                for k, field in enumerate(["annual", "IR", "variance_share"]):
                    for l, side in enumerate(["lo", "hi"]):
                        row[field + "_" + side] = (
                            ci[k][l, j] if draws is not None else np.nan
                        )
                summary.append(row)
        for period, part in [
            ("all", full[full.arm == a]),
            *[(str(k), g) for k, g in full[full.arm == a].groupby("stage")],
        ]:
            r = part.merge(
                v[["i", "segment", "active"]],
                left_on=["i", "stage"],
                right_on=["i", "segment"],
                suffixes=("", "_covered"),
            )
            g = coverage[
                (coverage.arm == a)
                & (coverage.method == method)
                & coverage.i.isin(part.i)
            ]
            cover.append(
                dict(
                    arm=a,
                    period=period,
                    method=method,
                    full_days=len(part),
                    covered_days=len(r),
                    full_IR=ir(part.active),
                    covered_IR=ir(r.active),
                    unexplained_active_sum=part.active.sum() - r.active.sum(),
                    sector_coverage=g.sector_held_cny.sum() / g.held_cny.sum(),
                    style_coverage=g.style_held_cny.sum() / g.held_cny.sum(),
                    joint_coverage=g.joint_held_cny.sum() / g.held_cny.sum(),
                    mean_index_sector_coverage=g.sector_index_weight.mean(),
                    mean_index_style_coverage=g.style_index_weight.mean(),
                )
            )
    save(pd.DataFrame(summary), "P1_1/components.csv")
    save(pd.DataFrame(cover), "P1_1/coverage.csv")
    difference = x.pivot(
        index=["arm", "i", "date", "segment"], columns="method", values=COMP
    ).dropna()
    diff = difference.xs("monthly_drift", level=1, axis=1) - difference.xs(
        "free_cap", level=1, axis=1
    )
    save(diff.reset_index(), "P1_1/primary_minus_secondary.parquet")
    v = sectors_all
    v["month"] = v.date.str[:7]
    selected = v.merge(mo, validate="m:1")
    rows = []
    for label, z in [
        ("67_months", selected),
        ("66_ex_transition", selected[selected.month != "2021-12"]),
        ("2021_2024", v[v.date < "2025"]),
        ("2025_2026", v[v.date >= "2025"]),
        *[(f"seg{s}", g) for s, g in v.groupby("segment")],
    ]:
        for level in ["industry", "cluster"]:
            daily = z.groupby(["arm", "method", "date", level])[
                [
                    "portfolio_weight",
                    "bench_weight",
                    "equity_scaled_active",
                    "allocation",
                    "fee_cny",
                ]
            ].sum()
            res = (
                daily.groupby(["arm", "method", level])
                .agg(
                    portfolio_weight=("portfolio_weight", "mean"),
                    bench_weight=("bench_weight", "mean"),
                    active_weight=("equity_scaled_active", "mean"),
                    allocation_daily=("allocation", "mean"),
                    fee_cny=("fee_cny", "sum"),
                    observations=("allocation", "size"),
                )
                .reset_index()
                .rename(columns={level: "group"})
            )
            rows.append(res.assign(period=label, level=level))
    save(pd.concat(rows), "P1_1/sector_summary.csv")
    top = []
    leaders = []
    counter = []
    for a in ARMS:
        ss = pd.concat(
            [
                pd.read_parquet(
                    OUT / "P1_3/security_days" / (a + "_" + str(s) + ".parquet")
                ).assign(segment=s)
                for s in [1, 2]
            ]
        )
        g = (
            ss.groupby("j")[["pnl", "excess_cny"]]
            .sum()
            .sort_values("pnl", ascending=False)
        )
        g["instrument"] = symbols[g.index]
        g["rank"] = np.arange(len(g)) + 1
        g["excess_rank"] = g.excess_cny.rank(ascending=False, method="min")
        leaders.append(g.reset_index().assign(arm=a))
        positive = g.pnl.clip(lower=0).sum()
        for k in [5, 10, 20]:
            t = g.head(k)
            top.append(
                dict(
                    arm=a,
                    k=k,
                    ids=" ".join(t.instrument),
                    positive_share=t.pnl.sum() / positive,
                    total_net_share=t.pnl.sum() / g.pnl.sum(),
                    excess_cny=t.excess_cny.sum(),
                    profit_hhi=((g.pnl.clip(lower=0) / positive) ** 2).sum(),
                )
            )
        t = ss[ss.j.isin(g.head(10).index)].copy()
        t["bad"] = (t.prior_value > 0) & (t.ri.isna() | t.pool_return.isna())
        t["delta"] = np.where(
            t.prior_value > 0, t.prior_value / t.prior_nav * (t.pool_return - t.ri), 0
        )
        change = t.groupby(["segment", "i"]).agg(
            delta=("delta", "sum"), missing=("bad", "any")
        )
        r = (
            full[full.arm == a]
            .assign(month=lambda z: z.date.dt.strftime("%Y-%m"))
            .merge(mo.rename(columns={"segment": "stage"}), validate="m:1")
            .set_index(["stage", "i"])
        )
        change.index.names = r.index.names
        r = r.join(change).fillna({"missing": False, "delta": 0})
        r["counterfactual_active"] = (r.active + r.delta).mask(r.missing.astype(bool))
        r["arm"] = a
        save(r.reset_index(), "P1_3/counterfactual/" + a + ".parquet")
        ok = r.dropna(subset=["counterfactual_active"])
        counter.append(
            dict(
                arm=a,
                days=len(r),
                covered=len(ok),
                original_IR=ir(r.active),
                matched_original_IR=ir(ok.active),
                counterfactual_IR=ir(ok.counterfactual_active),
            )
        )
    save(pd.concat(leaders), "P1_3/security_ranking.csv")
    save(pd.DataFrame(top), "P1_3/concentration.csv")
    save(pd.DataFrame(counter), "P1_3/counterfactual.csv")


if __name__ == "__main__":
    months = pd.read_csv(OUT / "monthly.csv")
    symbols = pd.read_csv(SEALED / "symbols.csv").instrument.to_numpy()
    if len(sys.argv) == 1:
        m = parent.Market("300")
        panel_days = dict(
            tuple(
                pd.read_parquet(OUT / "F0_data/attribution_panel.parquet").groupby(
                    "execution_i"
                )
            )
        )
        with mp.get_context("fork").Pool(10) as pool:
            pool.map(audit, [(a, s) for a in ARMS for s in [1, 2]], chunksize=1)
    summaries()

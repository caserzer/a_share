"""Monthly paired clocks, risk windows, transfer-neutral leg attribution and registered gates."""

import json
from runtime50f import (
    OUT,
    CAP,
    CLOCKS,
    MODES,
    np,
    pd,
    save,
    jsonout,
    read_book,
    matrix,
    parent,
    fc,
)
from stats50 import full_index

MONTHS = pd.period_range("2021-02", "2026-09", freq="M")


def name(t):
    return "_".join(map(str, t))


def anchor(cap, mode):
    return f"M2_liq_{cap}_{mode}" if cap == CAP else "S20_knn_" + mode


def data():
    frames = {}
    transfer_ledgers = []
    monitors = []

    def register(key, x, clock, mode, phase, tariff, cap, tr, mon):
        x = x.set_index(pd.to_datetime(x.date)).drop(columns="date").sort_index()
        x.index.name = "date"
        x["h5_nav"] = x.nav - x.ridge_nav
        tr = tr.copy()
        tr["signed_ridge_CNY"] = np.where(
            tr.sleeve < (5 if clock != "M2_liq" else 10),
            tr.cents
            / 100
            * np.select(
                [tr.event.eq("transfer_out"), tr.event.eq("earmark_in")],
                [-1, 1],
                default=0,
            ),
            0,
        )
        x["net_to_ridge"] = x.i.map(tr.groupby("i").signed_ridge_CNY.sum()).fillna(0.0)
        x["cum_to_ridge"] = x.net_to_ridge.cumsum()
        x["stock_exposure"] = x.stock_value / x.nav
        x["ridge_weight"] = x.ridge_nav / x.nav
        tags = dict(
            book=key, clock=clock, mode=mode, phase=phase, tariff=tariff, capital=cap
        )
        mon = mon.assign(**tags)
        monitors.append(mon)
        transfer_ledgers.append(tr.assign(**tags))
        frames[key] = (x, tags)

    for t in matrix():
        clock, mode, phase, tariff = t
        d = read_book(t, "daily")
        sl = read_book(t, "sleeves")
        o = read_book(t, "orders")
        sv = (
            sl.loc[sl.p < 5]
            .assign(w=lambda g: g.cash + g.earmark + g.receivable + g.stock_value)
            .groupby("i")
            .w.sum()
        )
        d["ridge_nav"] = d.i.map(sv)
        d["buy"] = d.i.map(
            (o.external.clip(lower=0) * o.price).groupby(o.i).sum()
        ).fillna(0.0)
        d["sell"] = d.i.map(
            (-o.external.clip(upper=0) * o.price).groupby(o.i).sum()
        ).fillna(0.0)
        register(
            name(t),
            d,
            clock,
            mode,
            phase,
            tariff,
            CAP,
            read_book(t, "transfer_ledger"),
            read_book(t, "corridor"),
        )
    for cap in (CAP, 20_000_000):
        for mode in MODES:
            pre = f"M2_liq_5000000_{mode}" if cap == CAP else f"replay_20m_{mode}"

            def f(s):
                return pd.read_parquet(OUT / "F0" / f"{pre}_{s}.parquet")

            register(
                anchor(cap, mode),
                f("daily"),
                "M2_liq",
                mode,
                0,
                "base",
                cap,
                f("transfers"),
                f("corridor"),
            )
    save(
        pd.concat(
            [ledger for ledger in transfer_ledgers if not ledger.empty],
            ignore_index=True,
        ),
        OUT / "M2/transfer_ledger.parquet",
    )
    allmon = pd.concat(monitors, ignore_index=True)
    save(allmon, OUT / "M2/daily_corridor.parquet")
    counts = (
        allmon.groupby(
            ["book", "clock", "mode", "phase", "tariff", "capital"], dropna=False
        )
        .agg(
            triggers=("trigger", "sum"),
            withheld_cents=("withheld_cents", "sum"),
            withhold_sessions=("withheld_cents", lambda x: x.gt(0).sum()),
            min_ridge_weight=("ridge_weight", "min"),
            max_ridge_weight=("ridge_weight", "max"),
            last_ridge_weight=("ridge_weight", "last"),
        )
        .reset_index()
    )
    save(counts, OUT / "M2/corridor_summary.csv")
    return frames


def interval(x, first, last):
    s = x.loc[first]
    e = x.loc[last]
    flow = e.cum_to_ridge - s.cum_to_ridge
    a = s[["ridge_nav", "h5_nav"]].to_numpy(float)
    b = e[["ridge_nav", "h5_nav"]].to_numpy(float)
    flows = np.array([flow, -flow])
    contrib = fc.leg_contributions(a, b, flows)
    ret = e.nav / s.nav - 1
    assert abs(contrib.sum() - ret) < 1e-12
    return ret, contrib, a / s.nav, (b - a - flows) / a, flows


def synthetic(x, cap, bench):
    first = parent.DAYS[int(x.i.iloc[0]) - 1]
    row = dict(
        nav=cap,
        ridge_nav=cap * 0.7,
        h5_nav=cap * 0.3,
        cum_to_ridge=0.0,
        stock_exposure=0.0,
        i=x.i.iloc[0] - 1,
    )
    return pd.concat([pd.DataFrame([row], index=[first]), x.iloc[:-1]]).assign(
        benchmark=lambda g: bench.reindex(g.index)
    )


def depth(x, col):
    v = x[col].to_numpy()
    drop = 1 - v / np.maximum.accumulate(v)
    t = int(drop.argmax())
    p = int(np.argmax(v[: t + 1]))
    hit = np.flatnonzero(v[t + 1 :] >= v[p])
    return (
        float(drop[t]),
        x.index[p],
        x.index[t],
        x.index[t + 1 + int(hit[0])] if len(hit) else pd.NaT,
    )


def summarize(frames):
    bmk = full_index()
    accounts = []
    monthrows = []
    years = []
    draw = []
    attribution = []
    daily = []
    normal = {}
    for key, (x, tags) in frames.items():
        cap = tags["capital"]
        normal[key] = synthetic(x, cap, bmk)
        z = x.iloc[:-1]
        bb = bmk.reindex(z.index)
        assert len(z) == 1390 and bb.notna().all()
        rr = z.nav.pct_change().iloc[1:]
        br = bb.pct_change().iloc[1:]
        act = rr - br
        markers = z.groupby(z.index.to_period("M")).apply(lambda a: a.index[-1])
        for mo in MONTHS:
            first, last = markers.loc[mo - 1], markers.loc[mo]
            ret, legs, _, _, flows = interval(x, first, last)
            block = x.loc[(x.index > first) & (x.index <= last)]
            monthrows.append(
                dict(
                    **tags,
                    month=str(mo),
                    net=ret,
                    ridge=legs[0],
                    h5=legs[1],
                    benchmark=bmk[last] / bmk[first] - 1,
                    net_to_ridge_CNY=flows[0],
                    fee=block.fee.sum(),
                    buy=block.buy.sum(),
                    sell=block.sell.sum(),
                    mean_stock_exposure=block.stock_exposure.mean(),
                )
            )
        vals = dict(
            **tags,
            days=len(x),
            end_nav=x.nav.iloc[-1],
            net=x.nav.iloc[-1] / cap - 1,
            fees=x.fee.sum(),
            buy=x.buy.sum(),
            sell=x.sell.sum(),
            mean_cash=(x.cash / x.nav).mean(),
            mean_stock_exposure=x.stock_exposure.mean(),
            IR=np.sqrt(252) * act.mean() / act.std(),
            beta=rr.cov(br) / br.var(),
            TE=np.sqrt(252) * act.std(),
            net_at_last_close=z.nav.iloc[-1] / cap - 1,
            terminal_stock_value=x.stock_value.iloc[-1],
            terminal_receivable=x.receivable.iloc[-1],
        )
        if "plan" in x:
            vals.update(
                fill=x.matched.sum() / x.plan.sum(),
                min_rate=x.min_triggers.sum() / x.trades.sum(),
                trades=x.trades.sum(),
                plan_CNY=x.plan.sum(),
                matched_CNY=x.matched.sum(),
            )
        accounts.append(vals)
        u = normal[key]
        prior_date = u.index[0]
        for yr, group in z.groupby(z.index.year):
            last = group.index[-1]
            base = u.loc[prior_date]
            end = u.loc[last]
            path = u.loc[prior_date:last]
            dd = depth(path, "nav")[0]
            r = end.nav / base.nav - 1
            benchmark = end.benchmark / base.benchmark - 1
            years.append(
                dict(
                    **tags,
                    year=yr,
                    last_ordinary_close=str(last.date()),
                    net=r,
                    benchmark=benchmark,
                    excess=r - benchmark,
                    mdd=dd,
                )
            )
            prior_date = last
        daily.append(
            x.assign(
                **tags, benchmark=bmk.reindex(x.index).where(x.index != x.index[-1])
            ).reset_index()
        )
    for key, (x, tags) in frames.items():
        u = normal[key].copy()
        u["relative"] = u.nav / u.benchmark
        windows = {
            "full": u,
            "seg1": u.loc["2021-01-11":"2025-02-28"],
            "seg2": u.loc["2025-03-03":"2026-10-09"],
        }
        peaks = {
            "historical_common": (
                pd.Timestamp("2021-02-19"),
                pd.Timestamp("2022-04-26"),
            )
        }
        for tag, window in windows.items():
            for series in ("nav", "relative"):
                d, p, t, r = depth(window, series)
                draw.append(
                    dict(
                        **tags,
                        window=tag,
                        series=series,
                        mdd=d,
                        peak=p,
                        trough=t,
                        recovery=r,
                        unrecovered=pd.isna(r),
                    )
                )
                if series == "nav":
                    peaks[tag] = (p, t)
        for tag, (p, t) in peaks.items():
            ar, ac, aw, al, af = interval(u, p, t)
            for capital in (CAP, 20_000_000):
                refname = anchor(capital, tags["mode"])
                ref = normal[refname]
                dr, dc, dw, dl, df = interval(ref, p, t)
                unit = (aw + dw) / 2 * (al - dl)
                wgt = (aw - dw) / 2 * (al + dl)
                np.testing.assert_allclose(unit + wgt, ac - dc, rtol=0, atol=1e-12)
                for k, leg in enumerate(("ridge", "h5")):
                    attribution.append(
                        dict(
                            **tags,
                            window=tag,
                            peak=p,
                            trough=t,
                            anchor=refname,
                            leg=leg,
                            candidate_decline=-ar,
                            parent_decline=-dr,
                            extra_depth_pp=(dr - ar) * 100,
                            candidate_peak_weight=aw[k],
                            parent_peak_weight=dw[k],
                            candidate_leg_pnl_rate=al[k],
                            parent_leg_pnl_rate=dl[k],
                            candidate_contribution_pp=100 * ac[k],
                            parent_contribution_pp=100 * dc[k],
                            extra_depth_leg_pp=100 * (dc[k] - ac[k]),
                            pnl_rate_gap_depth_pp=-100 * unit[k],
                            weight_gap_depth_pp=-100 * wgt[k],
                            candidate_net_inflow_CNY=af[k],
                            parent_net_inflow_CNY=df[k],
                            candidate_peak_exposure=u.loc[p, "stock_exposure"],
                            parent_peak_exposure=ref.loc[p, "stock_exposure"],
                            candidate_mean_exposure=u.loc[p:t, "stock_exposure"].mean(),
                            parent_mean_exposure=ref.loc[p:t, "stock_exposure"].mean(),
                        )
                    )
    a = pd.DataFrame(accounts)
    m = pd.DataFrame(monthrows)
    save(pd.concat(daily, ignore_index=True), OUT / "daily_accounts.parquet")
    for d, path in [
        (a, "accounts.csv"),
        (m, "monthly.csv"),
        (pd.DataFrame(years), "annual.csv"),
        (pd.DataFrame(draw), "M2/drawdowns.csv"),
        (pd.DataFrame(attribution), "M2/drawdown_attribution.csv"),
    ]:
        save(d, OUT / path)
    return a, m


def bootstrap_weights(lengths):
    rng = np.random.default_rng(4601)
    weights = []
    for n in lengths:
        start = rng.integers(0, n - 2, size=(10000, (n + 2) // 3))
        k = (start[:, :, None] + np.arange(3)).reshape(10000, -1)[:, :n]
        w = np.zeros((10000, n))
        np.add.at(w, (np.arange(10000)[:, None], k), 1)
        weights.append(w)
    return np.hstack(weights) / sum(lengths)


def paired(a, monthly):
    by = {
        k: g.set_index(pd.PeriodIndex(g.month, freq="M"))
        for k, g in monthly.groupby("book")
    }
    for v in by.values():
        assert v.index.equals(MONTHS)
    full = bootstrap_weights([68])
    strat = bootstrap_weights([49, 19])
    summary = []
    details = []
    ladder_rows = []

    def record(stage, label, clock, mode, phase, component, series):
        v = series.to_numpy(float) * 10000
        assert len(v) == 68 and np.isfinite(v).all()
        primary = full @ v
        supp = strat @ v
        tags = dict(
            stage=stage,
            comparison=label,
            clock=clock,
            mode=mode,
            phase=phase,
            component=component,
        )
        low, high = np.quantile(primary, [0.025, 0.975])
        sl, sh = np.quantile(supp, [0.025, 0.975])
        ranked = pd.Series(v, index=MONTHS)
        rec = dict(
            **tags,
            n=68,
            bp=v.mean(),
            lower=low,
            upper=high,
            strat_lower=sl,
            strat_upper=sh,
        )
        for n in (3, 6):
            omit = ranked.nlargest(n).index
            rec[f"drop{n}"] = ranked.drop(omit).mean()
            rec[f"omitted{n}"] = " ".join(map(str, omit))
        summary.append(rec)
        details.extend(
            dict(**tags, month=str(m), difference_bp=d) for m, d in zip(MONTHS, v)
        )
        return rec

    for mode in MODES:
        for phase in (0, 1):

            def series(clock):
                return by[name((clock, mode, phase, "base"))]

            for col in ("net", "ridge", "h5"):
                args = [
                    series(c)[col] * 10000
                    for c in (
                        "raw_open",
                        "raw_close",
                        "C_2step_proxy",
                        "C_2step_strict",
                        "D_close",
                    )
                ]
                dec = fc.decompose_timing_ladder_bp(
                    raw_open_bp=args[0],
                    raw_close_bp=args[1],
                    c_2step_proxy_bp=args[2],
                    c_2step_strict_bp=args[3],
                    d_close_bp=args[4],
                )
                ladder_rows.append(
                    dict(
                        mode=mode,
                        phase=phase,
                        component=col,
                        max_closure_error_bp=dec.closure_error_bp,
                    )
                )
                for ca, cb in [
                    ("C_2step_strict", "D_close"),
                    ("C_2step_proxy", "C_2step_strict"),
                    ("raw_close", "C_2step_proxy"),
                    ("raw_open", "raw_close"),
                    ("raw_open", "D_close"),
                ]:
                    record(
                        "M1_clocks",
                        ca + " - " + cb,
                        ca,
                        mode,
                        phase,
                        col,
                        series(ca)[col] - series(cb)[col],
                    )
                for cb in ("D_close", "raw_open"):
                    record(
                        "M1_nextopen",
                        "D_nextopen - " + cb,
                        "D_nextopen",
                        mode,
                        phase,
                        col,
                        series("D_nextopen")[col] - series(cb)[col],
                    )
            for cap in (CAP, 20_000_000):
                anc = anchor(cap, mode)
                record(
                    "decision",
                    "proxy - " + anc,
                    "C_2step_proxy",
                    mode,
                    phase,
                    "net",
                    series("C_2step_proxy").net - by[anc].net,
                )
    for clk in CLOCKS + ["D_nextopen", "M2_5m", "M2_20m"]:
        phases = (0,) if clk.startswith("M2_") else (0, 1)
        ds = []
        for p in phases:

            def k(mode):
                return (
                    anchor(CAP if clk == "M2_5m" else 20_000_000, mode)
                    if clk.startswith("M2_")
                    else name((clk, mode, p, "base"))
                )

            dif = by[k("band")].net - by[k("drift")].net
            ds.append(dif)
            record("M2_band", "band - drift", clk, "paired", p, "net", dif)
        if len(ds) == 2:
            record(
                "M2_band",
                "band - drift",
                clk,
                "paired",
                "phase_mean",
                "net",
                (ds[0] + ds[1]) / 2,
            )
    fee = []
    for t in matrix():
        if t[-1] != "tariff":
            continue
        ref = (*t[:3], "base")
        tr = a.loc[a.book == name(t)].iloc[0]
        ba = a.loc[a.book == name(ref)].iloc[0]
        r = record(
            "S1_fee",
            "tariff - base",
            t[0],
            t[1],
            0,
            "net",
            by[name(t)].net - by[name(ref)].net,
        )
        fee.append(
            dict(
                clock=t[0],
                mode=t[1],
                phase=0,
                base_nav=ba.end_nav,
                tariff_nav=tr.end_nav,
                terminal_gain_CNY=tr.end_nav - ba.end_nav,
                cumulative_gain_pp=(tr.net - ba.net) * 100,
                base_min_rate=ba.min_rate,
                tariff_min_rate=tr.min_rate,
                base_fees=ba.fees,
                tariff_fees=tr.fees,
                monthly_bp=r["bp"],
                lower=r["lower"],
                upper=r["upper"],
            )
        )
    summary = pd.DataFrame(summary)
    save(pd.DataFrame(details).astype({"phase": str}), OUT / "paired_months.parquet")
    save(summary, OUT / "paired_statistics.csv")
    save(pd.DataFrame(ladder_rows), OUT / "M1/clock_closure.csv")
    save(pd.DataFrame(fee), OUT / "S1/tariff_sensitivity.csv")
    return summary


def decision(accounts, stats):
    audits = pd.read_csv(OUT / "accounting_audit.csv")
    a = accounts.set_index("book")
    verdicts = {}
    gates = []
    f0 = json.loads((OUT / "F0/verification.log").read_text().split("\n", 1)[1])
    for mode in MODES:
        proxy = [a.loc[name(("C_2step_proxy", mode, p, "base"))] for p in (0, 1)]

        def metric(col):
            return {p: r[col] for p, r in enumerate(proxy)}

        def ok(clk):
            x = audits.loc[
                audits["mode"].eq(mode)
                & audits.clock.eq(clk)
                & audits.tariff.eq("base")
            ]
            return (
                len(x) == 2
                and x.share_error.eq(0).all()
                and x.min_sleeve_cash.min() >= -1e-7
                and x.filter(regex="_error$").max().max() < 0.005
            )

        ref5, ref20 = anchor(CAP, mode), anchor(20_000_000, mode)
        d = stats[
            (stats.stage == "decision") & (stats["mode"] == mode) & (stats.phase == 0)
        ].set_index("comparison")
        p5, p20 = d.loc["proxy - " + ref5], d.loc["proxy - " + ref20]
        args = dict(
            rebalance_mode=mode,
            parent_5m_continuous_ok=f0[f"5m_{mode}_custody_max_error_CNY"] < 0.005,
            self_financing_ok=ok("C_2step_proxy"),
            strict_accounting_ok=ok("C_2step_strict"),
            phase_fill_rates=metric("fill"),
            phase_mean_cash=metric("mean_cash"),
            phase_min_comm_rates=metric("min_rate"),
            phase_active_irs=metric("IR"),
            phase_realized_betas=metric("beta"),
            paired_68m_mean_vs_5m_m2_liq_bp=p5.bp,
            same_mode_5m_m2_liq_active_ir=a.at[ref5, "IR"],
            paired_68m_mean_vs_20m_bp=p20.bp,
            ci95_lower_68m_vs_20m_bp=p20.lower,
            same_mode_20m_realized_beta=a.at[ref20, "beta"],
        )
        out = fc.evaluate_continuous_5m_verdict(**args)
        verdicts[mode] = dict(daily_proxy_verdict=out, inputs=args)
        for n, val in [
            (
                1,
                args["self_financing_ok"]
                and args["strict_accounting_ok"]
                and args["parent_5m_continuous_ok"],
            ),
            (2, min(metric("fill").values()) >= 0.90),
            (
                3,
                max(metric("mean_cash").values()) <= 0.10
                and max(metric("min_rate").values()) < 0.25,
            ),
            (4, p5.bp >= 0 and proxy[0].IR > a.at[ref5, "IR"]),
            (
                5,
                p20.bp >= -10
                and p20.lower > -30
                and max(abs(r.beta - a.at[ref20, "beta"]) for r in proxy) <= 0.10,
            ),
        ]:
            gates.append(dict(mode=mode, gate=n, passed=bool(val)))
    verdicts["intraday_execution"] = "blocked_missing_intraday_execution_evidence"
    jsonout(verdicts, OUT / "verdicts.json")
    save(pd.DataFrame(gates), OUT / "gates.csv")


if __name__ == "__main__":
    frames = data()
    a, m = summarize(frames)
    stats = paired(a, m)
    decision(a, stats)

"""Registered calendar comparisons, leg accounting, deletion stress and switch-event statistics."""

from common48f import *
from statistics46 import contrasts
from collections import defaultdict


def months(d):
    t = d.iloc[:-1].copy().set_index("date")
    t.index = pd.to_datetime(t.index)
    t["crossed"] = 0
    return monthly(t, DAYS).reset_index()


def relbook(a, c, s):
    return OUT / "books" / a / str(c) / str(s)


def dd(g):
    x = np.r_[1, np.cumprod((1 + g.account) / (1 + g.benchmark))]
    return np.min(x / np.maximum.accumulate(x) - 1)


def leg_analysis():
    daily = []
    separate = []
    same = []
    summary = []
    for a in ["M2", "M2_liq"]:
        for s in [1, 2]:
            path = relbook(a, CAP, s)
            l = pd.read_parquet(path / "leg_daily.parquet").pivot(
                index="i", columns="leg", values="nav"
            )
            t = l.iloc[:-1].copy()
            net = t.pct_change()
            w = t.div(t.sum(axis=1), axis=0).shift(1)
            rb = full_index().reindex(DAYS[t.index]).pct_change().to_numpy()
            act = net.sub(rb, axis=0)
            z = pd.DataFrame(
                dict(
                    i=t.index,
                    arm=a,
                    segment=s,
                    ridge_weight=w.ridge,
                    h5_weight=w.h5,
                    active_ridge=act.ridge,
                    active_h5=act.h5,
                    weighted_active=(w * act).sum(axis=1, min_count=2),
                    fixed_active=0.7 * act.ridge + 0.3 * act.h5,
                    drift=(w.ridge - 0.7) * act.ridge + (w.h5 - 0.3) * act.h5,
                )
            )
            np.testing.assert_allclose(
                z.weighted_active.dropna(),
                risk(pd.read_parquet(book(a, CAP, s) / "daily.parquet")).active,
                atol=1e-12,
            )
            daily.append(z)
            h = "H5_T10" if a == "M2" else "H5_liq_T10"
            legs = [
                pd.read_parquet(book(n, c, s) / "daily.parquet").set_index("i")
                for n, c in [("A", 14_000_000), (h, 6_000_000)]
            ]
            joint = pd.read_parquet(book(a, CAP, s) / "daily.parquet").set_index("i")
            indep = legs[0].select_dtypes("number") + legs[1].select_dtypes("number")
            comp = pd.DataFrame(
                dict(
                    i=l.index,
                    arm=a,
                    segment=s,
                    joint_nav=joint.nav,
                    separate_nav=indep.nav,
                    nav_difference=joint.nav - indep.nav,
                    fee_saving=indep.fee - joint.fee,
                    net_flow_difference=joint.buy - joint.sell - indep.buy + indep.sell,
                )
            )
            separate.append(comp)
            op = pd.read_parquet(path / "same_open.parquet")
            money = [
                "external",
                "commission",
                "transfer",
                "stamp",
                "lot_shares",
                "lot_cny",
                "cash_feedback_shares",
                "cash_feedback_cny",
                "close_pnl",
            ]
            o = (
                op[op.clearing == "joint"]
                .set_index(["i", "j"])[money]
                .subtract(
                    op[op.clearing != "joint"].groupby(["i", "j"])[money].sum(),
                    fill_value=0,
                )
            )
            labels = op.drop_duplicates(["i", "j"]).set_index(["i", "j"])
            o = o.join(labels[["direction", "crossable"]]).reset_index()
            same.append(
                o.groupby("direction")[money + ["crossable"]]
                .sum()
                .reset_index()
                .assign(arm=a, segment=s)
            )
            saved = -o[["commission", "stamp", "transfer"]].sum().sum()
            intraday = o.close_pnl.sum()
            summary.append(
                dict(
                    arm=a,
                    segment=s,
                    end_joint_minus_separate=comp.nav_difference.iloc[-1],
                    path_fee_saving=comp.fee_saving.sum(),
                    same_open_fee_saving=saved,
                    same_open_fill_to_close=intraday,
                    later_inventory_cash_feedback=comp.nav_difference.iloc[-1]
                    - saved
                    - intraday,
                    leg_active_cov=act.ridge.cov(act.h5),
                    leg_active_corr=act.ridge.corr(act.h5),
                    mean_drift_ann=z.drift.mean() * 252,
                )
            )
    for x, path in [
        (daily, "daily_legs.parquet"),
        (separate, "independent_paths.parquet"),
        (same, "same_open_by_direction.csv"),
    ]:
        save(pd.concat(x), "P1_2/" + path)
    save(pd.DataFrame(summary), "P1_2/summary.csv")


def compare():
    risks = []
    month = []
    account = []
    variants = ["M2_liq_" + k for k in ["staticQ", "long120", "ood_guard"]]
    for a in ARMS + ["H5_liq_strict_top10_cash"] + variants:
        for s in [1, 2]:
            d = pd.read_parquet(book(a, CAP, s) / "daily.parquet")
            risks.append(risk(d).reset_index().assign(arm=a, stage=s))
            month.append(months(d).assign(arm=a, stage=s))
            account.append(
                dict(
                    arm=a,
                    stage=s,
                    days=len(d),
                    net=d.nav.iloc[-1] / CAP - 1,
                    fees=d.fee.sum(),
                    active_IR=ir(risk(d).active),
                    relative_mdd=dd(risk(d)),
                )
            )
    pre = pd.concat(risks)
    sealed = (
        pd.read_parquet(SEALED / "risk_daily.parquet")
        .query("capital==@CAP and arm in @ARMS")
        .dropna(subset=["active"])
    )
    check = sealed.merge(
        pre, on=["arm", "date"], validate="1:1", suffixes=("_sealed", "")
    )
    assert len(check) == len(sealed)
    np.testing.assert_allclose(check.active, check.active_sealed, atol=1e-14, rtol=0)
    continuous = {}
    for path in (OUT / "R1_2").glob("*/daily.parquet"):
        a = path.parent.name
        d = pd.read_parquet(path)
        r = risk(d)
        mo = months(d)
        assert (len(d), len(r), len(mo)) == (1391, 1389, 68)
        continuous[a] = d
        risks.append(r.reset_index().assign(arm=a, stage=0))
        month.append(mo.assign(arm=a, stage=0))
        account.append(
            dict(
                arm=a,
                stage=0,
                days=len(d),
                net=d.nav.iloc[-1] / CAP - 1,
                fees=d.fee.sum(),
                active_IR=ir(r.active),
                relative_mdd=dd(r),
            )
        )
    allmo = pd.concat(month)
    riskall = pd.concat(risks)
    save(allmo, "monthly.csv")
    save(riskall, "risk_daily.parquet")
    save(pd.DataFrame(account), "accounts.csv")
    wide = allmo.pivot(index=["stage", "month"], columns="arm", values="net")
    stats = []
    pairs = []
    groups = [
        ("F0_3", "H5_liq_T10", "H5_T10"),
        ("R1_2", "M2_liq_band", "M2_liq_drift"),
        ("R1_2", "M2_liq_band", "M2_band"),
        ("R1_3", "M2_liq", "M2_liq_staticQ"),
    ] + [("R1_3", a, "M2_liq") for a in variants]
    for item, a, b in groups:
        delta = (wide[a] - wide[b]).dropna().rename("delta").reset_index()
        assert len(delta) == (68 if item == "R1_2" else 67)
        pairs.append(delta.assign(arm=a, reference=b))
        stats.extend(contrasts(a + " minus " + b, delta))
        if item == "R1_2":
            slices = (
                pd.read_csv(SEALED / "months.csv")
                .query("arm=='A' and capital==@CAP")[["segment", "month"]]
                .rename(columns={"segment": "stage"})
            )
            sliced = slices.merge(
                delta.drop(columns="stage"), on="month", validate="1:1"
            )
            stats.extend(contrasts(a + " minus " + b + " original_segments", sliced))
    save(pd.concat(pairs), "paired_months.csv")
    save(pd.DataFrame(stats), "paired_statistics.csv")
    cp = OUT / "R1_2"
    assert (cp / "M2_liq_cut/boundary.csv").read_bytes() == (
        cp / "M2_liq_drift/boundary.csv"
    ).read_bytes()
    cut_day = pd.Timestamp("2025-03-03")
    left = continuous["M2_liq_drift"]
    right = continuous["M2_liq_cut"]
    np.testing.assert_array_equal(
        left.loc[left.date < str(cut_day.date()), "nav"],
        right.loc[right.date < str(cut_day.date()), "nav"],
    )
    rows = []
    for label, l, r in [
        ("cut_minus_drift", right, left),
        (
            "reset_minus_continuous",
            pd.read_parquet(book("M2_liq", CAP, 2) / "daily.parquet"),
            left,
        ),
    ]:
        x = risk(l)
        y = risk(r)
        ix = x.index.intersection(y.index)
        ix = ix[ix >= cut_day]
        g = x.loc[ix]
        h = y.loc[ix]
        m1 = months(l).set_index("month").net
        m2 = months(r).set_index("month").net
        matched = (m1 - m2).dropna()
        matched = matched[
            matched.index >= ("2025-03" if label.startswith("cut") else "2025-04")
        ]
        rows.append(
            dict(
                comparison=label,
                first=ix.min(),
                last=ix.max(),
                days=len(ix),
                months=len(matched),
                month_mean_bp=matched.mean() * 1e4,
                net_difference=(1 + g.account).prod() - (1 + h.account).prod(),
                ir_difference=ir(g.active) - ir(h.active),
                left_ir=ir(g.active),
                right_ir=ir(h.active),
            )
        )
    save(pd.DataFrame(rows), "R1_2/boundary_comparisons.csv")
    return pre, allmo


def time_stress(pre, mo):
    rows = []
    removed = []
    for a, p in pre[pre.arm.isin(ARMS)].groupby("arm"):
        validmonths = mo[mo.arm == a].copy()
        keyed = p.assign(month=p.date.dt.strftime("%Y-%m"))

        def record(stage, how, g, excluded):
            m = g.groupby(["stage", "month"])
            monthly_active = m.account.apply(
                lambda s: (1 + s).prod()
            ) - m.benchmark.apply(lambda s: (1 + s).prod())
            full = set(zip(validmonths.stage, validmonths.month))
            monthly_active = monthly_active[[k in full for k in monthly_active.index]]
            rows.append(
                (
                    a,
                    stage,
                    how,
                    len(g),
                    252 * g.active.mean(),
                    ir(g.active),
                    len(monthly_active),
                    (monthly_active > 0).mean(),
                )
            )
            removed.extend((a, stage, how, str(k)) for k in excluded)

        for sg, g in [("all", keyed), *list(keyed.groupby("stage"))]:
            for pct in [0.01, 0.03, 0.05]:
                take = g.nlargest(int(np.ceil(len(g) * pct)), "active").date
                record(sg, f"best_{pct:.0%}_days", g[~g.date.isin(take)], take.dt.date)
        for n in [3, 6]:
            kept = []
            drop = []
            for sg, g in keyed.groupby("stage"):
                mm = validmonths[validmonths.stage == sg].set_index("month").net
                bm = g.groupby("month").benchmark.apply(lambda s: (1 + s).prod() - 1)
                best = (mm - bm.reindex(mm.index)).nlargest(n).index
                rest = g[g.month.isin(mm.index.difference(best))]
                record(sg, f"drop{n}", rest, best)
                kept.append(rest)
                drop.extend(best)
            record("all", f"drop{n}", pd.concat(kept), drop)
    save(
        pd.DataFrame(
            rows,
            columns="arm stage deletion days annual_active active_IR months month_win_rate".split(),
        ),
        "P1_3/time_stress.csv",
    )
    save(
        pd.DataFrame(removed, columns="arm stage deletion removed".split()),
        "P1_3/removed.csv",
    )


def regime(pre):
    hist = pd.read_parquet(OUT / "R1_1/state_history.parquet").set_index("execution_i")
    pre = pre[pre.arm.isin(ARMS)].copy()
    legs = pd.read_parquet(OUT / "P1_2/daily_legs.parquet")
    series = pre.pivot(index=["stage", "i"], columns="arm", values="active")
    cond = []
    boot = []
    counts = []
    for (a, s), g in pre.groupby(["arm", "stage"]):
        for axis in ["amount", "disp"]:
            z = g.join(hist[[axis + "_state", axis + "_reason"]], on="i")
            assert z[axis + "_state"].notna().all()
            led = legs[(legs.arm == a) & (legs.segment == s)].set_index("i")
            for state in [
                "Q1_Bull_HighAct",
                "Q2_Bull_LowAct",
                "Q3_Bear_HighAct",
                "Q4_Bear_LowAct",
                "UNKNOWN",
            ]:
                t = z[z[axis + "_state"] == state]
                sg = series.loc[s].reindex(t.i)
                corr = (
                    led.reindex(t.i).active_ridge.corr(led.reindex(t.i).active_h5)
                    if len(led)
                    else sg.A.corr(sg["H5_liq_T10" if "liq" in a else "H5_T10"])
                )
                cond.append(
                    dict(
                        arm=a,
                        stage=s,
                        axis=axis,
                        state=state,
                        n=len(t),
                        net_ann=t.account.mean() * 252,
                        net_geometric_ann=np.expm1(np.log1p(t.account).mean() * 252),
                        active_ann=t.active.mean() * 252,
                        active_sum=t.active.sum(),
                        IR=ir(t.active),
                        beta=t.account.cov(t.benchmark) / t.benchmark.var(),
                        leg_active_corr=corr,
                        relative_mdd=dd(t) if len(t) else np.nan,
                        unknown_reason=",".join(t[axis + "_reason"].unique()),
                    )
                )
            assert sum(v["n"] for v in cond[-5:]) == len(g)
            assert abs(sum(v["active_sum"] for v in cond[-5:]) - g.active.sum()) < 1e-12
        ev = pd.read_parquet(OUT / "R1_1/shadow" / (a + "_" + str(s) + ".parquet"))
        ev["window"] = np.where(ev.lag <= 5, "1-5", "6-20")
        ev["active"] = ev.i.map(g.set_index("i").active)
        for k in ["gross", "fee", "net", "turnover", "fee_cny"]:
            ev[k + "_diff"] = ev["ordinary_" + k] - ev["immediate_" + k]
        metrics = [
            "active",
            "ordinary_net",
            "immediate_net",
            "gross_diff",
            "fee_diff",
            "net_diff",
            "turnover_diff",
            "fee_cny_diff",
        ]
        for (axis, origin, dest), v in ev.groupby(["axis", "origin", "destination"]):
            events = v.event.nunique()
            for window, size in [("1-5", 5), ("6-20", 15)]:
                tt = v[v.window == window]
                rr = tt.groupby(["cluster", "event"])[metrics].mean()
                counts.append(
                    (
                        a,
                        s,
                        axis,
                        origin,
                        dest,
                        window,
                        events,
                        len(rr),
                        len(tt),
                        events - int((tt.groupby("event").size() == size).sum()),
                    )
                )
                if len(rr) == 0:
                    continue
                cc = rr.groupby(level="cluster")
                k = len(cc)
                mean = rr.mean()
                lo = hi = np.full(len(metrics), np.nan)
                if k >= 2:
                    rng = np.random.default_rng(4601)
                    clusters = sorted(ev.loc[ev.axis == axis, "cluster"].unique())
                    nc = len(clusters)
                    ix = rng.integers(nc, size=(10000, nc))
                    num = cc.sum().reindex(clusters, fill_value=0).to_numpy()[ix].sum(1)
                    den = (
                        cc.size().reindex(clusters, fill_value=0).to_numpy()[ix].sum(1)
                    )
                    sample = num[den > 0] / den[den > 0, None]
                    lo, hi = np.quantile(sample, [0.025, 0.975], axis=0)
                boot.extend(
                    (a, s, axis, origin, dest, window, k, m, mean[m], l, h)
                    for m, l, h in zip(metrics, lo, hi)
                )
    save(pd.DataFrame(cond), "R1_1/quadrants.csv")
    save(
        pd.DataFrame(
            boot,
            columns="arm segment axis origin destination window clusters metric estimate lower upper".split(),
        ),
        "R1_1/events.csv",
    )
    save(
        pd.DataFrame(
            counts,
            columns="arm segment axis origin destination window events observed_events days truncated_events".split(),
        ),
        "R1_1/event_counts.csv",
    )


def inner_cond(pre):
    geom = pd.read_parquet(OUT / "R1_3/geometry.parquet")
    geom["i"] = DAYS.get_indexer(geom.signal_date) + 1
    rows = []
    for (a, s), g in pre[
        pre.arm.isin(["M2_liq", "M2_liq_staticQ", "M2_liq_long120", "M2_liq_ood_guard"])
    ].groupby(["arm", "stage"]):
        rr = pre[(pre.arm == "M2_liq") & (pre.stage == s)].set_index("i")
        path = book(a, CAP, s)
        alloc = (
            pd.read_parquet(path / "allocations.parquet")
            .query("phase>=10")
            .merge(
                pd.read_parquet(path / "orders.parquet")[["i", "j", "price"]],
                validate="m:1",
            )
        )
        sat = (
            pd.read_parquet(relbook(a, CAP, s) / "leg_daily.parquet")
            .query("leg=='h5'")
            .set_index("i")
            .nav.shift(1)
        )
        alloc["external_notional"] = alloc.external.abs() * alloc.price
        alloc["sleeve_notional"] = alloc.flow.abs() * alloc.price
        turnover = (
            alloc.groupby("i")[["external_notional", "sleeve_notional"]]
            .sum()
            .reindex(sat.index, fill_value=0)
            .div(sat, axis=0)
        )
        t = g.set_index("i").join(geom.set_index("i").state).join(turnover)
        t["state"] = t.state.fillna("NO_SIGNAL")
        t["delta"] = t.account - rr.account
        for tag, v in [("ALL", t), *list(t.groupby("state"))]:
            rows.append(
                (
                    a,
                    s,
                    tag,
                    len(v),
                    v.account.mean(),
                    v.delta.mean(),
                    v.external_notional.mean(),
                    v.sleeve_notional.mean(),
                )
            )
    save(
        pd.DataFrame(
            rows,
            columns="arm segment state days net_mean net_minus_baseline_mean satellite_external_turnover_mean satellite_flow_turnover_mean".split(),
        ),
        "R1_3/conditional.csv",
    )


if __name__ == "__main__":
    leg_analysis()
    pre, mo = compare()
    time_stress(pre, mo)
    regime(pre)
    inner_cond(pre)

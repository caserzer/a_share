from base import *
from yuan_inputs import matrices
from industry_data import sectors
from industry import sampled
from matching import covariates
from scipy.stats import rankdata
from functools import lru_cache
import ctypes as ct, subprocess, tempfile


def run():
    m = book43.book(False)
    src = matrices(m)
    cap, adv, _, _, _ = covariates(m)
    sector, names = sectors(m.days, m.symbols)
    idata = full_index().pct_change(fill_method=None)
    qcl = pd.read_parquet(book43.PRIVATE / "qfq_close.parquet").reindex(
        index=m.days, columns=m.symbols
    )
    ret = qcl.pct_change(fill_method=None)
    ix = idata.reindex(m.days)
    beta = (
        ret.rolling(60, min_periods=60)
        .cov(ix)
        .div(ix.rolling(60).var(), axis=0)
        .to_numpy()
    )
    mom = qcl.pct_change(20, fill_method=None).to_numpy()
    hh = target_grid(m, pd.read_parquet(RESULT / "scores_h5.parquet"), "score", "Pool")[
        0
    ]
    gap = src["open"] / src["pre_close"] - 1
    cost = []
    for s, lim in [(1, "up"), (-1, "down")]:
        score = gap * s
        distance = (src[lim] - src["open"]) * s / src[lim]
        extra = np.select(
            [(score > 0.05) | (distance <= 0.01), score > 0.03],
            [0.002, 0.001],
            default=0.0005,
        )
        cost.append(np.ascontiguousarray(extra))
    template = Path(staggered.__file__).with_suffix(".cpp").read_text()
    template = template.replace(
        'extern "C" int renew',
        'static const double *buycost,*sellcost; extern "C" void costs(const double *a,const double *b){buycost=a;sellcost=b;}\nextern "C" int renew',
    )
    template = template.replace(
        "proceeds+=h.second*price[h.first]",
        "proceeds+=h.second*price[h.first]*(1-sf-sellcost[size_t(i)*n+h.first])",
    ).replace("cash[p]+proceeds*(1-sf)", "cash[p]+proceeds")
    template = template.replace(
        "diff*(1+bf)", "diff*(1+bf+buycost[size_t(i)*n+j])"
    ).replace("diff*(1-sf)", "diff*(1-sf-sellcost[size_t(i)*n+j])")
    template = template.replace(
        "bf*ext:-sf*ext",
        "(bf+buycost[size_t(i)*n+e.stock])*ext:-(sf+sellcost[size_t(i)*n+e.stock])*ext",
    )
    match = []
    audits = []
    fl = []
    cash = []
    stress = []
    bucket = []
    overlap = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cost.cpp"
        path.write_text(template)
        so = path.with_suffix(".so")
        subprocess.run(
            ["g++", "-shared", "-fPIC", "-O3", str(path), "-o", str(so)], check=True
        )
        lib = ct.CDLL(str(so))
        lib.costs.argtypes = [ct.c_void_p] * 2
        lib.costs(*[x.ctypes.data for x in cost])
        old = staggered.kernel
        staggered.kernel = lru_cache(None)(lambda: lib)
        try:
            for stage, st, en in windows(m)[:2]:
                a, b = m.days.get_indexer(pd.to_datetime([st, en]))
                for arm, h, k in [
                    ("short10", 5, 10),
                    ("long10", 10, 10),
                    ("short30", 5, 30),
                    ("long30", 10, 30),
                ]:
                    d, t = staggered.replay(
                        m, hh, a, b, FEE["project"], hold=h, sleeves=h, denom=k
                    )
                    assert check(d, t, m, a, b) < 1e-8
                    stress.append(
                        sample_months(m, d, m.days[b]).assign(stage=stage, arm=arm)
                    )
                    cash.append(d.reset_index().assign(stage=stage, arm=arm))
                    t = pd.read_parquet(
                        OUT / f"B3_B4/orders/{stage}_project_{arm}.parquet"
                    )
                    wanted = t.flow + t.blocked
                    valid = wanted.abs() > 1e-12
                    g = t[valid].copy()
                    i = g.day.to_numpy()
                    j = g.stock.to_numpy()
                    side = np.sign(wanted[valid])
                    sgap = gap[i, j] * side
                    limit = np.where(side > 0, src["up"][i, j], src["down"][i, j])
                    dist = side * (limit - src["open"][i, j]) / limit
                    status = np.select(
                        [
                            src["halted"][i, j],
                            ~np.isfinite(limit),
                            dist <= 1e-8,
                            dist <= 0.01,
                        ],
                        [
                            "suspended",
                            "unknown_or_no_limit",
                            "at_limit_queue_unknown",
                            "within_1pct",
                        ],
                        default="ordinary",
                    )
                    g = g.assign(
                        stage=stage,
                        arm=arm,
                        date=m.days[i],
                        instrument=m.symbols[j],
                        side=side,
                        signed_gap=sgap,
                        limit_state=status,
                        planned=wanted[valid].abs(),
                        unfilled=g.blocked.abs(),
                        participation="unknown",
                    )
                    g["gap_bin"] = (
                        pd.cut(
                            g.signed_gap,
                            [-np.inf, 0, 0.03, 0.05, np.inf],
                            labels=["nonadverse", "0_3", "3_5", "gt5"],
                        )
                        .astype("string")
                        .fillna("unknown")
                    )
                    fl.append(g)
                    targ = t[t.target > 0].copy()
                    for e, sub in targ.groupby("day"):
                        pool = hh[e]
                        pool = pool[pool >= 0]
                        rnk = {s: n + 1 for n, s in enumerate(pool)}
                        selected = sub.stock.to_numpy()
                        j = sub.phase
                        top = set(selected)
                        rest = np.array([s for s in pool if s not in top], int)
                        if not len(pool) or e + 10 >= len(m.days):
                            continue
                        score = pd.DataFrame(
                            dict(
                                cap=cap[e - 1, pool],
                                beta=beta[e - 1, pool],
                                mom=mom[e - 1, pool],
                            ),
                            index=pool,
                        ).rank(pct=True)
                        aa = score.reindex(selected).to_numpy()
                        bb = score.reindex(rest).to_numpy()
                        diff = np.abs(aa[:, None] - bb[None, :])
                        sec = sector[e - 1]
                        eligible = (sec[selected, None] == sec[rest]) & (
                            sec[selected, None] > 0
                        )
                        mats = {}
                        for name, mask in [
                            ("base", eligible & (diff[:, :, :2] <= 0.10).all(2)),
                            ("momentum", eligible & (diff <= 0.10).all(2)),
                        ]:
                            picks = sampled(
                                int(m.days[e - 1].strftime("%Y%m%d")),
                                selected,
                                rest,
                                mask,
                            )
                            mats[name] = picks
                        op = m.planes[0]
                        for first, last in [(0, 5), (5, 10)]:
                            r = op[e + last] / op[e + first] - 1
                            poolmean = np.nanmean(r[pool])
                            for n, row in enumerate(sub.itertuples()):
                                s = row.stock
                                rank = rnk.get(s, np.nan)
                                prev = row.old_units > 0
                                meta = dict(
                                    stage=stage,
                                    arm=arm,
                                    date=m.days[e],
                                    instrument=m.symbols[s],
                                    rank=rank,
                                    buffered=prev and rank > k,
                                    incumbent=prev,
                                    rank1_10=rank <= 10,
                                    rank11_30=10 < rank <= 30,
                                    half=first // 5 + 1,
                                )
                                per = {}
                                for name, picks in mats.items():
                                    obs = picks[:, n] >= 0
                                    peer = np.where(
                                        obs, r[np.maximum(0, picks[:, n])], np.nan
                                    )
                                    per[name] = peer
                                    meta[name + "_matched"] = np.isfinite(peer).sum()
                                    meta[name + "_delta"] = (
                                        r[s] - np.nanmean(peer)
                                        if np.isfinite(peer).any()
                                        else np.nan
                                    )
                                shared = np.isfinite(per["base"]) & np.isfinite(
                                    per["momentum"]
                                )
                                meta["common_seed_count"] = shared.sum()
                                for name, val in per.items():
                                    meta[name + "_common"] = (
                                        r[s] - val[shared].mean()
                                        if shared.any()
                                        else np.nan
                                    )
                                match.append(
                                    dict(**meta, ret=r[s], pool_excess=r[s] - poolmean)
                                )
        finally:
            staggered.kernel = old
    save("B3/stress_months.csv", pd.concat(stress))
    save("B3/stress_daily.parquet", pd.concat(cash))
    g = pd.concat(fl)
    save("B3/order_diagnostics.parquet", g)
    g["external_abs"] = g.external.abs()
    by = (
        g.groupby(["stage", "arm", "side", "gap_bin", "limit_state"])
        .agg(
            orders=("flow", "size"),
            plan=("planned", "sum"),
            blocked=("unfilled", "sum"),
            actual=("external_abs", "sum"),
        )
        .reset_index()
    )
    save("B3/order_groups.csv", by)
    t = pd.DataFrame(match)
    save("B3/cohorts.parquet", t)
    save(
        "B3/cohort_summary.csv",
        t.groupby(
            ["stage", "arm", "half", "incumbent", "buffered", "rank1_10", "rank11_30"]
        )[
            [
                "ret",
                "pool_excess",
                "base_delta",
                "momentum_delta",
                "base_common",
                "momentum_common",
                "common_seed_count",
            ]
        ]
        .mean()
        .reset_index(),
    )


if __name__ == "__main__":
    run()

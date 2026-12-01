from base import *
from signal_engine import panel
from scipy.stats import rankdata
import warnings

warnings.filterwarnings("ignore", category=RuntimeWarning)


def run(h):
    folds = pd.read_parquet(RESULT / f"folds_h{h}.parquet").set_index("quarter")
    frame, cols = panel("alpha101", "300", h, evaluation=False)
    ic = pd.read_parquet(
        E44 / f"outputs/signals/alpha101/h{h}/daily_training_factor_ic.parquet"
    )[cols]
    days = ic.index
    states = (
        pd.read_parquet(E44 / "outputs/features/r78/states.parquet")
        .iloc[:, :4]
        .reindex(days)
        .to_numpy()
    )
    good = ic.notna().any(axis=1).to_numpy()
    support = (days >= "2018-04-23") & np.isfinite(states).all(1)
    mat = frame.groupby("signal_date")[f"m{h}"].first().reindex(days)
    obs = frame.groupby("signal_date").indices
    ref = (
        pd.read_parquet(RESULT / f"scores_h{h}.parquet")
        .set_index(["signal_date", "instrument"])
        .score
    )
    rows = []
    maps = []
    overlap = []
    for q, f in folds.iterrows():
        quarter = pd.Period(q)
        mature = mat.lt(quarter.start_time).to_numpy() & good
        hist = ic.loc[mature, f.candidates].mean().to_numpy()
        ss = states[mature & support]
        vec = (states - ss.mean(0)) / np.where(ss.std(0) > 1e-12, ss.std(0), 1)
        v = ic[f.candidates].to_numpy()
        for j in np.flatnonzero(
            (days.to_period("Q") == quarter) & (days >= "2021-01-08")
        ):
            t = days[j]
            sub = frame.iloc[obs[t]]
            x = sub[f.candidates].to_numpy(float)
            x = np.clip(x, *np.nanquantile(x, [0.01, 0.99], axis=0))
            sd = np.nanstd(x, axis=0, ddof=1)
            z = (
                np.nan_to_num(
                    (x - np.nanmean(x, axis=0)) / np.where(sd > 0, sd, np.nan)
                ).astype("f4")
                - f.center
            )
            y = sub[f"h{h}"].to_numpy()
            ok = np.isfinite(y)
            selected = {}
            neighbors = {}
            for name, length, n in [
                ("static", 0, 0),
                ("short", 60, 30),
                ("long", 120, 60),
            ]:
                ds = (
                    np.flatnonzero(mat.le(t).to_numpy() & good)[-length:]
                    if n
                    else np.array([], int)
                )
                ds = ds[support[ds]]
                ix = np.arange(10)
                near = np.array([], int)
                if n and len(ds) >= n and np.isfinite(vec[j]).all():
                    near = ds[
                        np.argsort(((vec[ds] - vec[j]) ** 2).sum(1), kind="stable")[:n]
                    ]
                    scores = np.nanmean(v[near], axis=0) * np.sign(hist)
                    ix = np.sort(
                        np.argsort(-np.nan_to_num(scores, nan=-np.inf), kind="stable")[
                            :10
                        ]
                    )
                    assert mat.iloc[near].max() <= t
                selected[name] = set(ix)
                neighbors[name] = set(near)
                s = z[:, ix] @ f.coefficients[ix] + f.target_mean
                if name == "short":
                    np.testing.assert_allclose(
                        s, ref.loc[t].reindex(sub.instrument), atol=1e-10, rtol=0
                    )
                ids = np.lexsort((sub.instrument.to_numpy(), s))[::-1][:10]
                rho = pear = np.nan
                if ok.sum() >= 3 and np.ptp(y[ok]) > 0 and np.ptp(s[ok]) > 0:
                    rho = np.corrcoef(rankdata(s[ok]), rankdata(y[ok]))[0, 1]
                    pear = np.corrcoef(s[ok], y[ok])[0, 1]
                independent = 0
                last = -h
                for k in sorted(near):
                    if k >= last + h:
                        independent += 1
                        last = k
                rows.append(
                    (
                        t,
                        q,
                        name,
                        ok.sum(),
                        rho,
                        pear,
                        np.nanmean(y[ids]) - np.nanmean(y),
                        bool(n and not len(near)),
                        j % h,
                        independent,
                    )
                )
                maps.append((t, name, f.candidates[ix].tolist(), days[near].tolist()))
            overlap.append(
                (
                    t,
                    len(selected["short"] & selected["long"]),
                    len(selected["static"] & selected["short"]),
                    len(neighbors["long"] & neighbors["short"]),
                )
            )
    d = pd.DataFrame(
        rows,
        columns="date quarter selector labels rank_ic pearson top10_less_pool fallback phase disjoint_selected_windows".split(),
    )
    save(f"B5/daily_h{h}.parquet", d)
    save(
        f"B5/choices_h{h}.parquet",
        pd.DataFrame(maps, columns=["date", "selector", "factors", "neighbors"]),
    )
    save(
        f"B5/overlap_h{h}.csv",
        pd.DataFrame(
            overlap,
            columns=[
                "date",
                "short_long_factors",
                "short_static_factors",
                "short_long_dates",
            ],
        ),
    )
    res = []
    for key, g in d.groupby("selector"):
        for label, vv in [
            ("all", d.date.notna()),
            *[(q, d.quarter.eq(q)) for q in d.quarter.unique()],
            *[(str(y), d.date.dt.year.eq(y)) for y in d.date.dt.year.unique()],
            *[(f"phase{i}", d.phase.eq(i)) for i in range(h)],
        ]:
            a = g.loc[vv.reindex(g.index), "rank_ic"].dropna()
            if len(a) < 3:
                continue
            corr = []
            for lag in range(1, min(len(a) // 2, 120)):
                ac = a.autocorr(lag)
                if not ac > 0:
                    break
                corr.append(ac)
            vsub = g.loc[a.index]
            res.append(
                dict(
                    h=h,
                    selector=key,
                    period=label,
                    n=len(a),
                    rank_ic=a.mean(),
                    pearson=vsub.pearson.mean(),
                    top10=vsub.top10_less_pool.mean(),
                    rank_icir=a.mean() / a.std(),
                    neff=len(a) / (1 + 2 * sum(corr)),
                    acf1=a.autocorr(),
                    fallback=vsub.fallback.mean(),
                )
            )
    save(f"B5/metrics_h{h}.csv", pd.DataFrame(res))
    p = d.pivot(index="date", columns="selector", values="rank_ic").dropna()
    # Cluster complete consecutive months, and recompute the daily-weighted paired statistic.
    months = pd.read_csv(RESULT / "mix_months.csv")
    out = []
    for a, b in [("short", "static"), ("long", "short"), ("long", "static")]:
        diff = (p[a] - p[b]).groupby(p.index.to_period("M")).agg(["sum", "count"])
        rng = np.random.default_rng(4601)
        bs = np.zeros((10000, 2))
        actual = np.zeros(2)
        for _, sg in months.groupby("stage"):
            ar = diff.loc[pd.PeriodIndex(sg.month, freq="M")].to_numpy()
            ix = rng.integers(len(ar) - 2, size=(10000, (len(ar) + 2) // 3))
            bs += ar[
                (ix[:, :, None] + np.arange(3)).reshape(10000, -1)[:, : len(ar)]
            ].sum(1)
            actual += ar.sum(0)
        lo, hi = np.quantile(bs[:, 0] / bs[:, 1], [0.025, 0.975])
        out.append((h, a, b, actual[1], actual[0] / actual[1], lo, hi))
    save(
        f"B5/paired_h{h}.csv",
        pd.DataFrame(out, columns="h arm reference n delta lower upper".split()),
    )


if __name__ == "__main__":
    run(int(sys.argv[1]))

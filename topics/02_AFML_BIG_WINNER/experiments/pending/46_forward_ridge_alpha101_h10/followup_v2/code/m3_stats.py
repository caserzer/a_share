from base import *
from followup_statistics import fit_bootstrap


def run():
    panel = pd.read_parquet(RESULT / "mix_daily.parquet")
    m = book43.book(False)
    idx = full_index()
    scores = pd.read_parquet(E45 / "followup_r2/results/scores.parquet")
    from warm import warm_scores

    path = OUT / "M3/warm_scores.parquet"
    warm = pd.read_parquet(path) if path.exists() else warm_scores()
    src = scores.dropna(subset=["B10"])
    paired = warm.merge(src, on=["signal_date", "instrument", "entry_idx"])
    assert len(paired) > 0
    np.testing.assert_allclose(paired.B10_x, paired.B10_y, rtol=0, atol=1e-10)
    src = pd.concat([warm[warm.signal_date < src.signal_date.min()], src])
    grid = target_grid(m, src, "B10", "Pool")[0]
    a = src.entry_idx.min()
    b = m.days.get_loc("2026-10-12") + 5
    sh, _ = staggered.replay(m, grid, int(a), b, FEE["project"], orders=False)
    shadow = pd.concat(
        [
            sh.nav.pct_change(fill_method=None).rename("stock"),
            idx.pct_change(fill_method=None).rename("market"),
        ],
        axis=1,
    ).dropna()
    hist = shadow.stock.rolling(60).cov(shadow.market) / shadow.market.rolling(60).var()
    metrics = []
    covars = []
    contrib = []
    bsout = []
    detail = []
    for col in ["H5_T10", "H10_T30"]:
        chunks = []
        mix = "mix_" + col.split("_")[0]
        for stage, g in panel.groupby("scope"):
            v = g.set_index("date")
            r = v[["Rbuf", col, "market", mix]].pct_change(fill_method=None).dropna()
            active = r.sub(r.market, axis=0)
            w = (0.7 * v.Rbuf / v[mix]).shift().loc[r.index]
            l = w * active.Rbuf
            s = (1 - w) * active[col]
            np.testing.assert_allclose(l + s, active[mix], atol=1e-12)
            pair = pd.DataFrame(
                dict(
                    ridge=active.Rbuf,
                    sat=active[col],
                    left=l,
                    right=s,
                    weight=w,
                    market=r.market,
                    stage=stage,
                )
            )
            chunks.append(pair)
            detail.append(pair.reset_index().assign(arm=col))
            for label, arr in [
                ("Rbuf", r.Rbuf),
                (col, r[col]),
                (mix, r[mix]),
                ("fixed70", 0.7 * r.Rbuf + 0.3 * r[col]),
            ]:
                dif = arr - r.market
                rel = (1 + arr).cumprod() / (1 + r.market).cumprod()
                metrics.append(
                    (
                        stage,
                        col,
                        label,
                        len(dif),
                        dif.mean(),
                        dif.std() * np.sqrt(252),
                        dif.mean() / dif.std() * np.sqrt(252),
                        (rel / rel.cummax().clip(lower=1) - 1).min(),
                        float(w.iloc[-1]),
                    )
                )
            prev = v[mix].shift().reindex(r.index)
            start = v[mix].iloc[0]
            contrib.append(
                (
                    stage,
                    col,
                    (prev * l).sum() / start,
                    (prev * s).sum() / start,
                    l.mean(),
                    s.mean(),
                    active.Rbuf.corr(active[col]),
                )
            )
            if col == "H5_T10":
                days = (
                    pd.read_csv(RESULT / "mix_months.csv").query("stage==@stage").month
                )
                # Beginning at the first common close, the theoretical vehicle starts at unit NAV.
                beta = r[col].cov(r.market) / r.market.var()
                lag = hist.shift().reindex(r.index)
                for label, betas in [
                    ("index", pd.Series(1.0, index=r.index)),
                    ("segment_beta", pd.Series(beta, index=r.index)),
                    ("lag60_beta", lag),
                ]:
                    ctrl = (1 + betas * r.market).cumprod(skipna=False)
                    if ctrl.isna().any():
                        raise ValueError("insufficient H5 shadow prior close")
                    baseline = 0.7 * v.Rbuf + 0.3 * ctrl.reindex(
                        v.index, fill_value=1.0
                    )
                    delta = r[mix] - baseline.pct_change().reindex(r.index)
                    rel = v[mix] / baseline
                    resid = r[col] - betas * r.market
                    ols = pd.DataFrame(dict(stock=resid, market=r.market))
                    # Re-estimate original H5 OLS inside each replicate for the hindsight clone.
                    from collections import defaultdict

                    sufficient = (
                        pd.DataFrame(
                            dict(
                                n=1,
                                x=r.market,
                                y=r[col],
                                xx=r.market**2,
                                xy=r.market * r[col],
                                resid=resid,
                            ),
                            index=r.index,
                        )
                        .groupby(r.index.to_period("M"))
                        .sum()
                        .loc[pd.PeriodIndex(days, freq="M")]
                        .to_numpy()
                    )
                    rng = np.random.default_rng(4601)
                    n = len(sufficient)
                    ix = (
                        rng.integers(n - 2, size=(10000, (n + 2) // 3))[:, :, None]
                        + np.arange(3)
                    ).reshape(10000, -1)[:, :n]
                    blocks = sufficient[ix].sum(1)
                    nobs, x, y, xx, xy, rs = blocks.T
                    bb = (xy - x * y / nobs) / (xx - x * x / nobs)
                    inter = (y - bb * x) / nobs
                    bsout.append(
                        (
                            stage,
                            label,
                            len(delta),
                            delta.mean(),
                            np.sqrt(252) * resid.mean() / resid.std(),
                            resid.cov(r.market) / r.market.var(),
                            betas.mean(),
                            betas.sub(1).clip(lower=0).mean(),
                            *np.quantile(inter, [0.025, 0.975]),
                            (rel / rel.cummax() - 1).min(),
                            baseline.iloc[-1],
                            v[mix].iloc[-1],
                        )
                    )
        p = pd.concat(chunks)
        total = len(p)

        def cov(x, y):
            return np.mean((x - x.mean()) * (y - y.mean()))

        for label, x, y, factor in [
            ("raw_cov", "ridge", "sat", 1),
            ("weighted_cov", "left", "right", 2),
            ("ridge_variance", "left", "left", 1),
            ("sat_variance", "right", "right", 1),
        ]:
            pooled = cov(p[x], p[y])
            within = sum(
                len(g) / total * cov(g[x], g[y]) for _, g in p.groupby("stage")
            )
            between = sum(
                len(g)
                / total
                * (g[x].mean() - p[x].mean())
                * (g[y].mean() - p[y].mean())
                for _, g in p.groupby("stage")
            )
            np.testing.assert_allclose(within + between, pooled, atol=1e-15)
            covars.append((col, label, within, between, pooled, factor))
        for stage, g in [("all", p), *p.groupby("stage")]:
            fixed = 0.7 * g.ridge + 0.3 * g.sat
            actual = g.left + g.right
            monthly = pd.read_csv(RESULT / "mix_months.csv")
            if stage != "all":
                monthly = monthly[monthly.stage == stage]
            corr = (monthly.Rbuf - monthly.market).corr(monthly[col] - monthly.market)
            contrib.append(
                (
                    stage,
                    col + "_drift_minus_fixed_variance",
                    np.var(actual) - np.var(fixed),
                    2 * (cov(g.left, g.right) - 0.21 * cov(g.ridge, g.sat)),
                    actual.mean(),
                    fixed.mean(),
                    corr,
                )
            )
    save(
        "M3/variance.csv",
        pd.DataFrame(
            covars, columns="satellite term within between total multiplier".split()
        ),
    )
    save("M3/daily.parquet", pd.concat(detail))
    save(
        "M3/metrics.csv",
        pd.DataFrame(
            metrics,
            columns="stage satellite account n active_mean TE IR relative_MDD last_lag_ridge_weight".split(),
        ),
    )
    save(
        "M3/contributions.csv",
        pd.DataFrame(
            contrib,
            columns="stage term ridge_or_variance sat_or_covariance mean_left mean_right correlation".split(),
        ),
    )
    save(
        "M3/beta_controls.csv",
        pd.DataFrame(
            bsout,
            columns="stage control days mix_minus_control_daily residual_IR unmatched_beta beta exposure_needing_finance alpha_lo alpha_hi relative_MDD control_end mix_end".split(),
        ),
    )


if __name__ == "__main__":
    run()

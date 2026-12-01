from base import *
from scipy.stats import rankdata


def medians(x, w):
    if np.ptp(w) == 0:
        return np.nan_to_num(np.nanmedian(x, axis=0))
    out = []
    for col in x.T:
        ok = np.isfinite(col) & (w > 0)
        ids = np.argsort(col[ok], kind="stable")
        v = col[ok][ids]
        if not len(v):
            out.append(0.0)
            continue
        ix = np.r_[0, 1 + np.flatnonzero(v[1:] != v[:-1])]
        cum = np.cumsum(np.add.reduceat(w[ok][ids], ix))
        half = cum[-1] / 2
        out.append(
            v[ix[np.searchsorted(cum, half, side="left")]] / 2
            + v[ix[np.searchsorted(cum, half, side="right")]] / 2
        )
    return np.array(out)


def run():
    assert medians(np.array([[1.0], [3.0], [9.0]]), np.array([1.0, 1.0, 2.0]))[0] == 6
    ci = book43.ci
    cols = ci.COLS
    train = ci.prepare()
    f = book43.frozen(False).query("signal_date>='2021-01-08'")
    test = pd.read_parquet(
        E44 / "outputs/features/r78/300.parquet",
        columns=["signal_date", "instrument", "entry_idx", "h10", *cols],
    ).merge(f, validate="1:1")
    assert len(test) == len(f)
    res = []
    coefs = []
    folds = []
    years = []
    for q, g in test.groupby(test.signal_date.dt.to_period("Q")):
        tr = train[train.h10_mature.lt(q.start_time)]
        out = g[["signal_date", "instrument", "entry_idx", "R", "h10"]].copy()
        base_sd = None
        for name in ["exp", "roll", "decay"]:
            fit = (
                tr[tr.signal_date >= q.start_time - pd.DateOffset(years=3)]
                if name == "roll"
                else tr
            )
            age = (q.start_time - fit.signal_date).dt.days.to_numpy() / 365.2425
            u = 2 ** (-age / 2) if name == "decay" else np.ones(len(fit))
            neff = u.sum() ** 2 / (u @ u)
            x = fit[cols].to_numpy(float)
            y = fit.target_rank.to_numpy()
            med = medians(x, u)
            x = np.where(np.isfinite(x), x, med)
            mu = np.average(x, axis=0, weights=u)
            x -= mu
            sd = np.sqrt(np.average(x * x, axis=0, weights=u))
            sd[sd < 1e-12] = 1.0
            x /= sd
            if name == "exp":
                base_sd = sd
            z = g[cols].to_numpy(float)
            z = (np.where(np.isfinite(z), z, med) - mu) / sd
            ym = np.average(y, weights=u)
            xm = np.average(x, axis=0, weights=u)
            x -= xm
            z -= xm
            gram = x.T @ (u[:, None] * x)
            rhs = x.T @ (u * (y - ym))
            for year, ix in fit.groupby(fit.signal_date.dt.year).indices.items():
                years.append(
                    (str(q), name, year, len(ix), sum(u[ix]), sum(u[ix]) / u.sum())
                )
            for scale, mult in [
                ("native", 1.0),
                ("Nexp", len(tr) / u.sum()),
                ("Neff", neff / u.sum()),
            ]:
                coef = np.linalg.solve(gram * mult + 10 * np.eye(len(cols)), rhs * mult)
                pred = z @ coef + ym
                out[name + "_" + scale] = pred
                if name == "exp":
                    np.testing.assert_allclose(pred, g.R, atol=1e-8, rtol=0)
                folds.append(
                    (
                        str(q),
                        name,
                        scale,
                        len(tr),
                        len(fit),
                        fit.signal_date.min(),
                        fit.signal_date.max(),
                        u.sum() * mult,
                        neff,
                        u.max() * mult,
                        10 / (u.sum() * mult),
                        np.max(abs(pred - g.R)),
                    )
                )
                for j, c in enumerate(cols):
                    coefs.append(
                        (
                            str(q),
                            name,
                            scale,
                            c,
                            coef[j],
                            coef[j] / sd[j] * base_sd[j],
                            np.mean(abs(z[:, j] * coef[j])),
                        )
                    )
        res.append(out)
    frame = pd.concat(res)
    save("R2/scores.parquet", frame)
    save(
        "R2/folds.csv",
        pd.DataFrame(
            folds,
            columns="quarter model scale Nexp rows first last weight Neff max_weight lambda_per_weight max_score_change".split(),
        ),
    )
    save(
        "R2/coefficients.csv",
        pd.DataFrame(
            coefs,
            columns="quarter model scale feature coef common_scale_coef mean_abs_contribution".split(),
        ),
    )
    save(
        "R2/years.csv",
        pd.DataFrame(years, columns="quarter model year rows weight share".split()),
    )
    m = book43.book(False)
    series = []
    ms = []
    ic = []
    for arm in [c for c in frame if c.endswith(("_native", "_Nexp", "_Neff"))]:
        p = book43.pack(m, frame, frame[arm])
        for scope, st, en in windows(m):
            d = book43.mode_run(m, p, (st, en, en), 1)
            series.append(d.reset_index().assign(arm=arm, stage=scope))
            if arm == "exp_Nexp":
                np.testing.assert_allclose(
                    d.nav,
                    pd.read_parquet(RESULT / f"books/Rbuf/project/{scope}.parquet").nav,
                    atol=1e-8,
                    rtol=0,
                )
            if scope.startswith("seg"):
                ms.append(
                    sample_months(m, d, pd.Timestamp(en)).assign(arm=arm, stage=scope)
                )
        for t, g in frame.groupby("signal_date"):
            v = g[[arm, "h10"]].dropna()
            if len(v) > 2:
                ic.append(
                    (
                        arm,
                        t,
                        len(v),
                        v.corr(method="spearman").iloc[0, 1],
                        len(
                            set(g.nlargest(len(g) // 10, arm).instrument)
                            & set(g.nlargest(len(g) // 10, "R").instrument)
                        ),
                    )
                )
    save(
        "R2/rank_ic.csv",
        pd.DataFrame(ic, columns=["arm", "date", "n", "ic", "head_overlap"]),
    )
    save("R2/accounts.parquet", pd.concat(series))
    mo = pd.concat(ms)
    save("R2/months.csv", mo)
    p = mo.pivot(index=["stage", "month"], columns="arm", values="net")
    contrast = []
    for col in p:
        contrast += contrasts(col, (p[col] - p.exp_Nexp).rename("delta").reset_index())
    save("R2/contrasts.csv", pd.DataFrame(contrast))


if __name__ == "__main__":
    run()

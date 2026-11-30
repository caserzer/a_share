from env45 import *
from signal_engine import panel
import json, warnings


def build():
    f, cols = panel("alpha101", "300", 5)
    ic = pd.read_parquet(SRC / "daily_training_factor_ic.parquet")[cols]
    dates = ic.index
    v = ic.to_numpy()
    valid = np.isfinite(v).any(axis=1)
    mat = f.groupby("signal_date").m5.first().reindex(dates)
    states = (
        pd.read_parquet(EP / "outputs/features/r78/states.parquet")
        .iloc[:, :4]
        .reindex(dates)
        .to_numpy()
    )
    z2 = (
        pd.read_parquet(next(ROOT.parent.glob("42_*/state/results/states.parquet")))
        .set_index("signal_date")
        .Z2.reindex(dates)
    )
    states5 = np.column_stack([states, z2])
    complete = np.isfinite(states5).all(axis=1)
    mods = json.loads((SRC / "models.json").read_text())
    y = (
        f.groupby("signal_date").h5.rank()
        / (1 + f.groupby("signal_date").h5.transform("count"))
        - 0.5
    )
    z = np.empty((len(f), len(cols)), np.float32)
    groups = f.groupby("signal_date").indices
    for ids in groups.values():
        raw = f.iloc[ids][cols].to_numpy(float)
        lo, hi = np.nanquantile(raw, [0.01, 0.99], axis=0)
        cl = np.clip(raw, lo, hi)
        sd = np.nanstd(cl, axis=0, ddof=1)
        z[ids] = np.nan_to_num(
            (cl - np.nanmean(cl, axis=0)) / np.where(sd > 0, sd, np.nan)
        )
    rows = []
    audit = []
    folds = []
    for q in dates[dates >= "2020-08-03"].to_period("Q").unique():
        cut = q.start_time
        mature = mat.lt(cut).to_numpy() & valid
        hist = np.nanmean(v[mature], axis=0)
        avail = np.flatnonzero(np.isfinite(hist))
        cand = avail[np.argsort(-abs(hist[avail]), kind="stable")[:40]]
        names = np.array(cols)[cand]
        direction = np.sign(hist[cand])
        model = mods.get(str(q))
        if model:
            np.testing.assert_array_equal(cand, model["candidate"])
        fit = f.m5.lt(cut) & y.notna()
        x = z[fit][:, cand].astype(float)
        yc = y[fit].to_numpy()
        center = x.mean(axis=0)
        x -= center
        coef = np.linalg.solve(x.T @ x + 10 * np.eye(len(cand)), x.T @ (yc - yc.mean()))

        def norm(vec, h):
            sd = np.nanstd(vec[h], axis=0)
            return (vec - np.nanmean(vec[h], axis=0)) / np.where(sd > 1e-12, sd, 1.0)

        orig = norm(states, mature)
        five = norm(states5, mature & complete)
        design = np.column_stack([np.ones(len(v)), five[:, :4]])
        resid = five.copy()
        coef5 = np.linalg.lstsq(
            design[mature & complete], five[mature & complete, 4], rcond=1e-12
        )[0]
        resid[:, 4] -= design @ coef5
        folds.append(
            dict(
                quarter=str(q),
                training_rows=fit.sum(),
                last_maturity=f.loc[fit, "m5"].max(),
                candidates=names.tolist(),
                c1=coef.tolist(),
                z2_fit=coef5.tolist(),
            )
        )
        for j in np.flatnonzero((dates.to_period("Q") == q) & (dates >= "2020-08-03")):
            t = dates[j]
            h = np.flatnonzero(mat.le(t).to_numpy() & valid)[-60:]
            common = h[complete[h]]
            ids = groups[t]
            g = f.iloc[ids]
            out = g[["signal_date", "instrument", "entry_idx"]].copy()
            cc = z[ids][:, cand] - center
            if model:
                raw = g[names].to_numpy(float)
                raw = (
                    (
                        np.where(np.isfinite(raw), raw, np.array(model["median"])[cand])
                        - np.array(model["mean"])[cand]
                    )
                    / np.array(model["sd"])[cand]
                    * np.array(model["candidate_coef"])[cand]
                )
            for label, domain, vec in [
                ("shadow", h, orig),
                ("0", common, five[:, :4]),
                ("1", common, resid),
            ]:
                present = np.isfinite(vec[domain]).all(axis=1)
                domain = domain[present]
                fallback = (
                    len(domain) < 30
                    or not np.isfinite(vec[j]).all()
                    or (label != "shadow" and not complete[j])
                )
                chosen = (
                    np.array([], int)
                    if fallback
                    else domain[
                        np.argsort(
                            ((vec[domain] - vec[j]) ** 2).sum(axis=1), kind="stable"
                        )[:30]
                    ]
                )
                sel = (
                    np.arange(10)
                    if fallback
                    else np.sort(
                        np.argsort(
                            -np.nan_to_num(
                                np.nanmean(v[np.ix_(chosen, cand)], axis=0) * direction,
                                nan=-np.inf,
                            ),
                            kind="stable",
                        )[:10]
                    )
                )
                c = cc[:, sel] @ coef[sel] + yc.mean()
                if label == "shadow":
                    out["shadow"] = c
                elif model:
                    out["B1" + label] = c
                    out["B0" + label] = (
                        raw[:, sel].sum(axis=1) + model["candidate_intercept"]
                    )
                audit.append(
                    dict(
                        signal=t,
                        arm=label,
                        fallback=fallback,
                        domain=len(domain),
                        neighbors=dates[chosen].tolist(),
                        max_maturity=mat.iloc[chosen].max(),
                        factors=names[sel].tolist(),
                    )
                )
            rows.append(out)
    frame = pd.concat(rows, ignore_index=True)
    ref = pd.read_parquet(
        OUT / "scores.parquet", columns=["signal_date", "instrument", "C1"]
    )
    cmp = frame.merge(ref, validate="1:1")
    np.testing.assert_allclose(cmp.shadow, cmp.C1, atol=1e-10, rtol=0)
    frame.to_parquet(RES / "scores.parquet", index=False)
    pd.DataFrame(audit).to_parquet(RES / "signal_audit.parquet")
    pd.DataFrame(folds).to_parquet(RES / "folds.parquet")


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    build()

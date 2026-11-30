"""Generate both B10 horizons with the registered maturity and distance support."""
import json
import warnings
from context46 import E42, E44, E45, RESULT, np, pd
from signal_engine import panel


def neighbors(vec, j, domain):
    if len(domain)<30 or not np.isfinite(vec[j]).all():
        return np.array([],int)
    return domain[np.argsort(((vec[domain]-vec[j])**2).sum(axis=1),kind='stable')[:30]]


def build(horizon):
    frame, columns = panel("alpha101", "300", horizon)
    source = E44 / f"outputs/signals/alpha101/h{horizon}"
    ic = pd.read_parquet(source / "daily_training_factor_ic.parquet")[columns]
    models = json.loads((source / "models.json").read_text())
    dates = ic.index
    maturity_col = f"m{horizon}"
    maturity = frame.groupby("signal_date")[maturity_col].first().reindex(dates)
    state = pd.read_parquet(E44 / "outputs/features/r78/states.parquet").iloc[:, :4].reindex(dates).to_numpy()
    values = ic.to_numpy()
    valid = np.isfinite(values).any(axis=1)
    support = (dates >= "2018-04-23") & np.isfinite(state).all(axis=1)
    z2=pd.read_parquet(E42/'state/results/states.parquet').set_index('signal_date').Z2.reindex(dates)
    legacy=np.isfinite(state).all(axis=1)&np.isfinite(z2.to_numpy())
    np.testing.assert_array_equal(support[valid],legacy[valid])
    # Equal masks imply identical standardized coordinates, neighbors and subsequent scores.
    # The scoring function itself has no Z2 argument.
    assert neighbors(np.full((31,4),np.nan),30,np.arange(30)).size==0
    assert neighbors(np.ones((31,4)),30,np.arange(29)).size==0
    groups = frame.groupby("signal_date").indices
    outcomes = frame.groupby("signal_date")[f"h{horizon}"]
    y = outcomes.rank() / (1 + outcomes.transform("count")) - .5
    z = np.empty((len(frame), len(columns)), np.float32)
    for ids in groups.values():
        raw = frame.iloc[ids][columns].to_numpy(float)
        lo, hi = np.nanquantile(raw, [.01, .99], axis=0)
        clipped = np.clip(raw, lo, hi)
        sd = np.nanstd(clipped, axis=0, ddof=1)
        z[ids] = np.nan_to_num((clipped - np.nanmean(clipped, axis=0)) / np.where(sd > 0, sd, np.nan))
    rows, audit, folds, shadow = [], [], [], []
    for q in dates[dates >= "2021-01-08"].to_period("Q").unique():
        cut = q.start_time
        mature = maturity.lt(cut).to_numpy() & valid
        hist = np.nanmean(values[mature], axis=0)
        avail = np.flatnonzero(np.isfinite(hist))
        cand = avail[np.argsort(-np.abs(hist[avail]), kind="stable")[:40]]
        np.testing.assert_array_equal(cand, models[str(q)]["candidate"])
        fit = frame[maturity_col].lt(cut) & y.notna()
        x = z[fit][:, cand].astype(float)
        center = x.mean(axis=0)
        x -= center
        yc = y[fit].to_numpy()
        coef = np.linalg.solve(x.T @ x + 10 * np.eye(len(cand)), x.T @ (yc - yc.mean()))
        scale = np.std(state[mature & support], axis=0)
        vec = (state - state[mature & support].mean(axis=0)) / np.where(scale > 1e-12, scale, 1.)
        if horizon==5:
            sd0=np.nanstd(state[mature],axis=0)
            full_vec=(state-np.nanmean(state[mature],axis=0))/np.where(sd0>1e-12,sd0,1.)
        names = np.asarray(columns)[cand]
        folds.append(dict(quarter=str(q), candidates=names.tolist(), coefficients=coef.tolist(),
                          center=center.tolist(), target_mean=yc.mean(), rows=int(fit.sum()),
                          latest_maturity=frame.loc[fit, maturity_col].max(), state_days=sum(mature & support)))
        for j in np.flatnonzero((dates.to_period("Q") == q) & (dates >= "2021-01-08")):
            t = dates[j]
            domain = np.flatnonzero(maturity.le(t).to_numpy() & valid)[-60:]
            original_domain=domain[np.isfinite(state[domain]).all(axis=1)]
            np.testing.assert_array_equal(domain[support[domain]],domain[legacy[domain]])
            domain = domain[support[domain]]
            chosen = neighbors(vec,j,domain)
            sel = np.arange(10)
            if len(chosen):
                signed = np.nanmean(values[np.ix_(chosen, cand)], axis=0) * np.sign(hist[cand])
                sel = np.sort(np.argsort(-np.nan_to_num(signed, nan=-np.inf), kind="stable")[:10])
                assert maturity.iloc[chosen].max() <= t
            ids = groups[t]
            out = frame.iloc[ids][["signal_date", "instrument", "entry_idx"]].copy()
            out["score"] = (z[ids][:, cand] - center)[:, sel] @ coef[sel] + yc.mean()
            if horizon==5:
                old_neighbors=neighbors(full_vec,j,original_domain)
                old_sel=np.arange(10)
                if len(old_neighbors):
                    signed=np.nanmean(values[np.ix_(old_neighbors,cand)],axis=0)*np.sign(hist[cand])
                    old_sel=np.sort(np.argsort(-np.nan_to_num(signed,nan=-np.inf),kind='stable')[:10])
                shadow.extend((z[ids][:,cand]-center)[:,old_sel] @ coef[old_sel]+yc.mean())
            rows.append(out)
            audit.append(dict(signal=t, neighbors=dates[chosen].tolist(), latest_maturity=maturity.iloc[chosen].max(),
                              factors=names[sel].tolist(), fallback=len(chosen)==0))
    out = pd.concat(rows, ignore_index=True)
    if horizon == 5:
        keys = ["signal_date", "instrument", "entry_idx"]
        old = pd.read_parquet(E45 / "followup_r2/results/scores.parquet", columns=keys + ["B10"])
        old = old[old.signal_date >= "2021-01-08"]
        old_c1=pd.read_parquet(E45/'outputs/scores.parquet',columns=keys+['C1'])
        c1_check=out[keys].assign(rebuilt=shadow).merge(old_c1,on=keys,validate='1:1')
        assert len(c1_check)==len(out)
        np.testing.assert_allclose(c1_check.rebuilt,c1_check.C1,rtol=0,atol=1e-10)
        paired = out.merge(old, on=keys, validate="1:1")
        assert len(paired) == len(old) == len(out)
        np.testing.assert_allclose(paired.score, paired.B10, atol=1e-10, rtol=0)
        (RESULT / "score_parity.json").write_text(json.dumps(dict(rows=len(paired), c1_max_error=(c1_check.rebuilt-c1_check.C1).abs().max(), max_error=(paired.score-paired.B10).abs().max())))
    out.to_parquet(RESULT / f"scores_h{horizon}.parquet", index=False)
    pd.DataFrame(audit).to_parquet(RESULT / f"neighbors_h{horizon}.parquet", index=False)
    pd.DataFrame(folds).to_parquet(RESULT / f"folds_h{horizon}.parquet", index=False)
    print(horizon, len(out), flush=True)


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    import sys
    build(int(sys.argv[1]))

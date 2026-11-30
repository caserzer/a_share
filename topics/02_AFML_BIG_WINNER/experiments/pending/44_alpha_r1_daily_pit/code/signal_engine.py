"""Mature daily CSI300 IC selection, expanding quarterly Ridge and frozen transfer."""
import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.linalg import solve
from scipy.stats import rankdata

from prepare_signals import COLS, KEY, OUT

ARMS = ["static","rolling","state","random","fixed_all","full"]
FIRST = pd.Timestamp("2021-01-08")
LAMBDA = 10.0
SEED = 4401
STATE_COLUMNS = ["index_ret20","index_vol20","breadth","dispersion"]


def panel(family, pool, horizon, evaluation=False):
    source_pool = "800" if pool=="800ex300" else pool
    key_columns = KEY+["in300","entry_idx",f"h{horizon}",f"m{horizon}"]
    path = OUT/"features/r78"/f"{source_pool}.parquet"
    filt = [("signal_date",">=",FIRST)] if evaluation else []
    if pool=="800ex300":
        filt.append(("in300","=",False))
    table = pd.read_parquet(path,columns=key_columns+(COLS if family=="r78" else []),filters=filt or None)
    cols = COLS
    if family!="r78":
        alpha_path = OUT/"features/alpha101"/f"{pool}.parquet"
        import pyarrow.parquet as pq
        cols = sorted(c for c in pq.read_schema(alpha_path).names if c.startswith("alpha"))
        if not cols:
            raise ValueError(alpha_path)
        feats = pd.read_parquet(alpha_path,columns=KEY+cols,filters=filt[:1] if evaluation else None)
        assert not feats.duplicated(KEY).any()
        table = table.merge(feats,on=KEY,how="left",validate="1:1",indicator=True)
        if not table._merge.eq("both").all():
            raise ValueError(f"incomplete published alpha key coverage in {pool}: {table._merge.value_counts()}")
        del table["_merge"]
    table = table.sort_values(KEY).reset_index(drop=True)
    return table, cols


def daily_ic_and_target(frame, cols, horizon):
    """Spearman on each factor's observed pairs, including tied observations."""
    y = frame[f"h{horizon}"].to_numpy()
    x = frame[cols].to_numpy(dtype=float)
    target = np.full(len(y),np.nan)
    rows = []
    for date, ids in frame.groupby("signal_date", sort=True).indices.items():
        ix = ids[np.isfinite(y[ids])]
        result = np.full(len(cols), np.nan)
        if len(ix) >= 3:
            yy = y[ix]
            target[ix] = rankdata(yy)/(len(ix)+1)-.5
            values = x[ix]
            patterns = {}
            for col, mask in enumerate(np.isfinite(values).T):
                patterns.setdefault(mask.tobytes(), []).append(col)
            for key, group in patterns.items():
                ok = np.frombuffer(key, dtype=bool)
                if ok.sum()<3:
                    continue
                response = rankdata(yy[ok])
                response -= response.mean()
                features = rankdata(values[np.ix_(ok,group)],axis=0)
                features -= features.mean(axis=0)
                den = np.sqrt(np.sum(features**2,axis=0)*np.sum(response**2))
                result[group] = np.divide(response@features,den,out=np.full(len(group),np.nan),where=den>0)
        rows.append((date, *result))
    return pd.DataFrame(rows,columns=["signal_date"]+cols).set_index("signal_date"), target


def fit_quarter(x, y, candidate):
    # Match the historical Ridge transform, including the median for each missing input.
    x = np.array(x, dtype=float, order="F", copy=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        med = np.nan_to_num(np.nanmedian(x,axis=0),nan=0.)
    for j, m in enumerate(med):
        z = x[:,j]
        z[~np.isfinite(z)] = m
    mu = x.mean(axis=0)
    sd = x.std(axis=0)
    sd[sd<1e-12] = 1.
    x -= mu
    x /= sd
    ym = y.mean()
    # Center again to obtain sklearn Ridge's unpenalized intercept even under roundoff.
    xc = x.mean(axis=0)
    x -= xc
    gram = x.T@x + np.eye(x.shape[1])*LAMBDA
    rhs = x.T@(y-ym)
    full = solve(gram,rhs,assume_a="pos")
    part = np.zeros_like(full)
    part[candidate] = solve(gram[np.ix_(candidate,candidate)],rhs[candidate],assume_a="pos")
    return dict(median=med.tolist(), mean=mu.tolist(), sd=sd.tolist(), full=full.tolist(),
                candidate_coef=part.tolist(), full_intercept=float(ym-xc@full),
                candidate_intercept=float(ym-xc@part))


def top_or_static(v, candidate, static):
    """Insufficient individual ICs take the lowest ranks, then training priority."""
    values = np.nan_to_num(v[candidate],nan=-np.inf)
    return candidate[np.argsort(-values,kind="stable")[:len(static)]]


def means(values):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore",category=RuntimeWarning)
        return np.nanmean(values,axis=0)


def train(family,h):
    home = OUT/"signals"/family/f"h{h}"
    home.mkdir(parents=True,exist_ok=True)
    frame, cols = panel(family,"300",h)
    ic, y = daily_ic_and_target(frame,cols,h)
    ic.to_parquet(home/"daily_training_factor_ic.parquet")
    dates = ic.index
    maturities = frame.groupby("signal_date")[f"m{h}"].first().reindex(dates)
    state = pd.read_parquet(OUT/"features/r78/states.parquet")[STATE_COLUMNS].reindex(dates)
    vv = state.to_numpy()
    xi = frame[cols].to_numpy()
    ic_rows = ic.to_numpy()
    have_ic = np.isfinite(ic_rows).any(axis=1)
    all_rows = []
    models = {}
    fit_rows = []
    for q in dates[dates>=FIRST].to_period("Q").unique():
        cut = q.start_time
        ok = frame[f"m{h}"].lt(cut).to_numpy() & np.isfinite(y)
        usable_days = maturities.lt(cut).to_numpy() & have_ic
        hist = means(ic_rows[usable_days])
        eligible = np.flatnonzero(np.isfinite(hist))
        order = eligible[np.argsort(-abs(hist[eligible]),kind="stable")]
        candidate = order[:40]
        static = candidate[:10]
        if not len(candidate):
            raise ValueError(f"no trainable factors in {q}")
        model = fit_quarter(xi[ok],y[ok],candidate)
        sgn = np.sign(np.nan_to_num(hist,nan=0.))
        state_hist = vv[usable_days]
        loc = np.nanmean(state_hist,axis=0)
        scale = np.nanstd(state_hist,axis=0)
        scale[scale<1e-12] = 1.
        scaled = (vv-loc)/scale
        model.update(columns=cols,candidate=candidate.tolist(),static=static.tolist(),sign=sgn.tolist(),
                     state_mean=loc.tolist(),state_sd=scale.tolist(),lambda_ridge=LAMBDA)
        models[str(q)] = model
        train_days = frame.loc[ok,"signal_date"]
        last_mature = frame.loc[ok,f"m{h}"].max()
        assert last_mature < cut
        fit_rows.append(dict(quarter=str(q),rows=int(ok.sum()),first_signal=train_days.min(),
                             last_signal=train_days.max(),days=train_days.nunique(),max_maturity=last_mature,
                             start=cut,candidates=len(candidate),active=len(static)))
        for j in np.flatnonzero((dates.to_period("Q")==q) & (dates>=FIRST)):
            t = dates[j]
            past = np.flatnonzero(maturities.le(t).to_numpy() & have_ic)[-60:]
            selected = {name:static for name in ARMS[:4]}
            neighbor = rand = np.array([],dtype=int)
            reason = "history_lt_60" if len(past)<60 else ""
            if not reason:
                selected["rolling"] = top_or_static(means(ic_rows[past])*sgn,candidate,static)
                rng = np.random.default_rng(np.random.SeedSequence([SEED,h,t.toordinal()]))
                rand = np.sort(rng.choice(past,size=30,replace=False))
                selected["random"] = top_or_static(means(ic_rows[rand])*sgn,candidate,static)
                dist = np.sum((scaled[past]-scaled[j])**2,axis=1)
                valid = np.isfinite(dist)
                if valid.sum()>=30:
                    eligible_days = past[valid]
                    neighbor = eligible_days[np.argsort(dist[valid],kind="stable")[:30]]
                    selected["state"] = top_or_static(means(ic_rows[neighbor])*sgn,candidate,static)
                else:
                    reason = "missing_market_state"
            fmt = lambda idx: [str(dates[v].date()) for v in idx]
            rec = dict(quarter=str(q),signal_date=t,
                       mature_through=maturities.iloc[past].max() if len(past) else pd.NaT,
                       history=fmt(past),neighbors=fmt(neighbor),random_days=fmt(rand),
                       history_count=len(past),fallback=reason)
            assert pd.isna(rec["mature_through"]) or rec["mature_through"]<=t
            for name, spec in selected.items():
                rec[name] = [cols[i] for i in spec]
            all_rows.append(rec)
    pd.DataFrame(fit_rows).to_csv(home/"training_folds.csv",index=False)
    pd.DataFrame(all_rows).to_parquet(home/"masks.parquet",index=False,compression="zstd")
    (home/"models.json").write_text(json.dumps(models,allow_nan=False))
    print("trained",family,h,len(fit_rows),flush=True)


def score(family,h,pool):
    home = OUT/"signals"/family/f"h{h}"
    models = json.loads((home/"models.json").read_text())
    masks = pd.read_parquet(home/"masks.parquet").set_index("signal_date")
    frame, cols = panel(family,pool,h,evaluation=True)
    scores = frame[KEY+["entry_idx",f"h{h}",f"m{h}"]].rename(columns={f"h{h}":"h_label",f"m{h}":"maturity"}).copy()
    for arm in ARMS:
        scores[arm] = np.nan
    cq = frame.signal_date.dt.to_period("Q")
    pieces = []
    for q, ix in frame.groupby(cq).indices.items():
        model = models[str(q)]
        assert cols == model["columns"]
        x = frame.iloc[ix][cols].to_numpy(float)
        x = (np.where(np.isfinite(x),x,model["median"])-model["mean"])/model["sd"]
        full = x@model["full"] + model["full_intercept"]
        active = np.array(model["candidate"])
        part = x[:,active] * np.array(model["candidate_coef"])[active]
        current = frame.iloc[ix]
        days, dayid = np.unique(current.signal_date,return_inverse=True)
        ms = masks.loc[days]
        scores.loc[ix,"full"] = full
        scores.loc[ix,"fixed_all"] = part.sum(axis=1) + model["candidate_intercept"]
        for arm in ARMS[:4]:
            mult = np.array([[cols[k] in names for k in active] for names in ms[arm]])
            scores.loc[ix,arm] = np.einsum("ij,ij->i",part,mult[dayid],optimize=False)+model["candidate_intercept"]
        # Contributions are exactly reconstructible from the persisted raw inputs, quarterly
        # median/mean/sd/coefficients and daily masks. This numeric trace independently checks it.
        sample = np.unique(np.r_[0,len(ix)//2,len(ix)-1])
        for ii in sample:
            for j,k in enumerate(active):
                pieces.append((current.signal_date.iloc[ii],current.instrument.iloc[ii],cols[k],part[ii,j],
                               cols[k] in ms.state.iloc[dayid[ii]]))
    assert np.isfinite(scores[ARMS]).all().all()
    scores.to_parquet(home/f"{pool}.tmp",index=False,compression="zstd")
    (home/f"{pool}.tmp").replace(home/f"{pool}.parquet")
    pd.DataFrame(pieces,columns=KEY+["factor","unmasked_contribution","selected_by_state"]).to_parquet(home/f"contribution_audit_{pool}.parquet",index=False)
    diag = []
    for t, g in scores.groupby("signal_date",sort=True):
        y = g.h_label.to_numpy()
        n = len(g)
        ok = np.isfinite(y)
        ybin = np.full(n,-1,dtype=int)
        if np.any(ok):
            ix = np.flatnonzero(ok)
            # EP43 realized decile convention, ascending realized return then instrument.
            order = ix[np.argsort(y[ix],kind="stable")]
            ybin[order] = 1+10*np.arange(len(order))//len(order)
        for arm in ARMS:
            ranks = g[arm].to_numpy()
            choice = np.argsort(ranks,kind="stable")[::-1][:n//10]
            defined = ybin[choice]>0
            r = rankdata(ranks[ok])
            yr = rankdata(y[ok])
            corr = np.corrcoef(r,yr)[0,1] if len(r)>2 and r.std()>0 and yr.std()>0 else np.nan
            diag.append((t,arm,n,ok.sum(),len(choice),defined.sum(),(ybin[choice][defined]<=5).sum(),corr))
    pd.DataFrame(diag,columns=["signal_date","arm","eligible","labelled","selected_d10","labelled_d10","in_d1_d5","rankic"]).to_parquet(home/f"daily_diagnostics_{pool}.parquet",index=False)
    print("scored",family,h,pool,len(scores),flush=True)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode",choices=["train","score","all"])
    p.add_argument("family",choices=["r78","alpha101"])
    p.add_argument("h",type=int,choices=[5,10])
    p.add_argument("--pools",nargs="+",default=["300","800","800ex300"],choices=["300","800","800ex300"])
    a = p.parse_args()
    if a.mode in ("train","all"):
        train(a.family,a.h)
    if a.mode in ("score","all"):
        for pool in a.pools:
            score(a.family,a.h,pool)

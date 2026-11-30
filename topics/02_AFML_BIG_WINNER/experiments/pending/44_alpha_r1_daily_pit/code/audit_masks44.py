"""Audit quarterly training cutoffs, selected factors, neighbor clocks and control draws."""
import argparse
import json

import numpy as np
import pandas as pd

from signal_engine import OUT, SEED, STATE_COLUMNS


def run(family,h):
    home = OUT/"signals"/family/f"h{h}"
    models = json.loads((home/"models.json").read_text())
    masks = pd.read_parquet(home/"masks.parquet")
    ic = pd.read_parquet(home/"daily_training_factor_ic.parquet")
    raw = pd.read_parquet(OUT/"features/r78/300.parquet", columns=["signal_date",f"m{h}"])
    mat = raw.groupby("signal_date")[f"m{h}"].first().reindex(ic.index)
    known = ic.notna().any(axis=1)
    states = pd.read_parquet(OUT/"features/r78/states.parquet")[STATE_COLUMNS].reindex(ic.index)
    audits = []
    factors = []
    overlaps = []
    for q, g in masks.groupby("quarter",sort=True):
        model = models[q]
        cols = pd.Index(model["columns"])
        train = ic.loc[mat.lt(pd.Period(q).start_time) & known]
        ic_mean = train.mean()
        expected_candidates = ic_mean.abs().dropna().sort_values(ascending=False,kind="stable").index[:40]
        assert expected_candidates.tolist()==cols[model["candidate"]].tolist()
        signs = np.sign(ic_mean.fillna(0))
        np.testing.assert_array_equal(signs,model["sign"])
        scale = states.loc[train.index].std(ddof=0).mask(lambda s:s<1e-12,1)
        np.testing.assert_allclose(scale,model["state_sd"])
        k = min(10,len(expected_candidates))
        eligible = list(expected_candidates)
        for r in g.itertuples():
            history = mat.index[known & mat.le(r.signal_date)][-60:]
            pd.testing.assert_index_equal(pd.to_datetime(list(r.history)),history,check_names=False)
            if len(history)<60:
                assert r.fallback=="history_lt_60"
                assert all(set(getattr(r,a))==set(r.static) for a in ("rolling","state","random"))
                continue
            dist = ((states.loc[history]-states.loc[r.signal_date])/scale).pow(2).sum(axis=1,min_count=4)
            closest = dist.dropna().sort_values(kind="stable").index[:30]
            if len(closest)==30:
                pd.testing.assert_index_equal(pd.to_datetime(list(r.neighbors)),closest,check_names=False)
            rng = np.random.default_rng(np.random.SeedSequence([SEED,h,r.signal_date.toordinal()]))
            random = history[np.sort(rng.choice(len(history),size=30,replace=False))]
            pd.testing.assert_index_equal(pd.to_datetime(list(r.random_days)),random,check_names=False)
            assert list(r.static)==eligible[:k]
            for name, chosen in [("rolling",history),("state",closest),("random",random)]:
                if name=="state" and len(closest)<30:
                    assert set(r.state)==set(r.static)
                    continue
                ordered = ic.loc[chosen,eligible].mean().mul(signs[eligible]).fillna(-np.inf)
                selected = ordered.sort_values(ascending=False,kind="stable").index[:k].tolist()
                assert selected==list(getattr(r,name)),(q,r.signal_date,name)
            overlaps.append(dict(quarter=q,signal_date=r.signal_date,k=k,
                                 state_rolling=len(set(r.state)&set(r.rolling)),state_random=len(set(r.state)&set(r.random)),
                                 state_static=len(set(r.state)&set(r.static))))
        audits.append(dict(quarter=q,days=len(g),train_factor_ic_days=len(train),
                           max_training_maturity=mat.loc[train.index].max(),
                           first_prediction=g.signal_date.min(),fallback_days=(g.fallback!="").sum(),
                           min_history=g.history_count.min(),max_history=g.history_count.max(),
                           median_neighbors=g.neighbors.str.len().median(),
                           median_random_days=g.random_days.str.len().median()))
        for j,c in enumerate(cols):
            factors.append(dict(quarter=q,factor=c,training_days=train[c].count(),mean_rankic=ic_mean[c],
                                direction=signs[c],candidate=c in expected_candidates,static=c in eligible[:k],
                                training_median=model["median"][j],training_mean=model["mean"][j],
                                training_sd=model["sd"][j],full_coef=model["full"][j],
                                candidate_coef=model["candidate_coef"][j],
                                active_in_rolling=sum(c in row for row in g["rolling"]),
                                active_in_state=sum(c in row for row in g.state),
                                active_in_random=sum(c in row for row in g.random)))
    pd.DataFrame(audits).to_csv(home/"mask_clock_audit.csv",index=False)
    pd.DataFrame(factors).to_csv(home/"quarterly_factor_audit.csv",index=False)
    pd.DataFrame(overlaps).to_parquet(home/"mask_overlap.parquet",index=False)
    print("clock and selection audit",family,h,len(masks),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("family",choices=["r78","alpha101"])
    p.add_argument("h",type=int,choices=[5,10])
    a=p.parse_args()
    run(a.family,a.h)

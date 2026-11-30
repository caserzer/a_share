"""Audit frozen masks and replay two post-hoc scoring counterfactuals.

Opposition means an original-direction coefficient times its historical marginal
factor RankIC sign is negative. Absolute coefficient shares use the sum of the
absolute standardized-input coefficients, not portfolio weights or contributions
to realized P&L. Daily mask counts use all 1391 predictions. RankIC conditions
on observed labels and nonconstant scores and groups by the signal date.

A subset replay fits the same quarterly Ridge with only that day's chosen
columns. A remove_opp replay retains only chosen sign-aligned contributions,
without rescaling or renormalizing. Both keep the frozen candidate pool, chosen
factor names, training vintage, horizon, instrument count, and fee schedule.
Annual accounts start with cash and settle on each window's last open. The
published original-segment year slices are reported separately.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.linalg import solve
from scipy.stats import rankdata

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "code"))
from signal_engine import panel
from account44 import FEE, kernel, market, run_book, target_grid

KEY = ["signal_date", "instrument"]
CASES = [("alpha101", 5, "Top10", "paper"), ("r78", 10, "D10", "project")]


def rank_ic(scores, labels):
    valid = np.isfinite(labels)
    if valid.sum() < 3:
        return np.nan
    a, b = rankdata(scores[valid]), rankdata(labels[valid])
    return np.corrcoef(a,b)[0,1] if min(a.std(), b.std()) > 0 else np.nan


def max_disjoint(calendar, neighbors, horizon):
    # Starts H sessions apart can share an endpoint price, but no one-session return.
    chosen = 0
    previous = -horizon
    starts = np.sort(calendar.get_indexer(pd.to_datetime(neighbors)))
    assert starts.min() >= 0
    for i in starts:
        if i >= previous + horizon:
            chosen += 1
            previous = i
    return chosen


def sufficient_statistics(f,y,quarter,candidates,model,h):
    cols = [model["columns"][i] for i in candidates]
    med,mean,scale = [np.array(model[k])[candidates] for k in ("median","mean","sd")]
    cut = pd.Period(quarter).start_time
    valid = f[f"m{h}"].lt(cut) & y.notna()
    assert f.loc[valid,f"m{h}"].max() < cut
    raw = f.loc[valid,cols].to_numpy(float)
    x = (np.where(np.isfinite(raw),raw,med) - mean)/scale
    center = x.mean(axis=0)
    x -= center
    target = y[valid].to_numpy()
    target_center = target.mean()
    gram = x.T@x + 10*np.eye(len(cols))
    rhs = x.T@(target-target_center)
    fitted = np.asarray(model["candidate_coef"])[candidates]
    np.testing.assert_allclose(solve(gram,rhs,assume_a="pos"),fitted,rtol=1e-7,atol=2e-9)
    return gram,rhs,med,mean,scale,center,target_center


def score_case(family,h,seats,fee,calendar):
    home = ROOT/f"outputs/signals/{family}/h{h}"
    models = json.loads((home/"models.json").read_text())
    masks = pd.read_parquet(home/"masks.parquet").set_index("signal_date")
    archive = pd.read_parquet(home/"300.parquet")
    f,cols = panel(family,"300",h)
    by_day = f[f"h{h}"].groupby(f.signal_date)
    y = by_day.rank() / (1+by_day.transform("count")) - .5
    snapshots, audit, each_q, ic = [],[],[],[]
    for q, mask in masks.groupby("quarter"):
        mod = models[q]
        candidates = np.asarray(mod["candidate"])
        cc = np.asarray(cols)[candidates]
        beta = np.asarray(mod["candidate_coef"])[candidates]
        sign = np.asarray(mod["sign"])[candidates]
        opposed = beta*sign < 0
        each_q.append(dict(family=family,h=h,quarter=q,candidates=len(cc),opposed=int(opposed.sum()),
                           opposed_abs_coef_share=abs(beta[opposed]).sum()/abs(beta).sum()))
        gram,rhs,med,mu,sd,xc,ym = sufficient_statistics(f,y,q,candidates,mod,h)
        frames = f[f.signal_date.isin(mask.index)]
        for t,g in frames.groupby("signal_date"):
            g = g.sort_values("instrument")
            raw = g[cc].to_numpy(float)
            x = (np.where(np.isfinite(raw),raw,med)-mu)/sd
            frame = g[KEY+["entry_idx"]].copy()
            ranks = mask.loc[t]
            common = len(set(ranks.state)&set(ranks["rolling"]))
            nonoverlap = max_disjoint(calendar,ranks.neighbors,h)
            label = g[f"h{h}"].to_numpy()
            nseats = 10 if seats=="Top10" else len(g)//10
            for arm in ("state","rolling"):
                selected = np.flatnonzero(np.isin(cc,ranks[arm]))
                coef = beta[selected]
                local = x[:,selected]
                bad = opposed[selected]
                # The same quarterly training observations, centering, penalty and marginal signs
                # are used for all daily refits. Only the design columns change.
                sub = solve(gram[np.ix_(selected,selected)],rhs[selected],assume_a="pos")
                frozen = local@coef + mod["candidate_intercept"]
                disc = local[:,bad]@coef[bad]
                remain = frozen-disc
                refit = local@sub + ym-xc[selected]@sub
                frame[arm+"_check"] = frozen
                frame[arm+"_remove_opp"] = remain
                frame[arm+"_subset"] = refit
                ranked = lambda score: set(np.argsort(score,kind="stable")[::-1][:nseats])
                top = ranked(frozen)
                audit.append(dict(family=family,h=h,quarter=q,signal_date=t,arm=arm,
                                  common_factors=common,max_disjoint_neighbors=nonoverlap,
                                  active=len(coef),opposed=bad.sum(),opposed_abs_coef_share=abs(coef[bad]).sum()/abs(coef).sum(),
                                  subset_opposed=(sub*sign[selected]<0).sum(),changed_coef_sign=(np.sign(sub)!=np.sign(coef)).sum(),
                                  top_overlap_remove=len(top&ranked(remain))/nseats,top_overlap_subset=len(top&ranked(refit))/nseats))
                ic.extend(dict(family=family,h=h,signal_date=t,score=name,rankic=rank_ic(value,label)) for name,value in
                          [(arm,frozen),(arm+"_opposed_only",disc),(arm+"_remove_opp",remain),(arm+"_subset",refit)])
            snapshots.append(frame)
    scored = pd.concat(snapshots,ignore_index=True).merge(archive[KEY+["fixed_all","state","rolling"]],on=KEY,validate="1:1")
    for arm in ["state","rolling"]:
        np.testing.assert_allclose(scored[arm],scored.pop(arm+"_check"),atol=1e-10,rtol=1e-11)
    fix = pd.read_parquet(home/"daily_diagnostics_300.parquet").query("arm=='fixed_all'")
    ic.extend(dict(family=family,h=h,signal_date=r.signal_date,score="fixed_all",rankic=r.rankic) for r in fix.itertuples())
    return scored,audit,each_q,ic


def book_years(scored,family,h,seats,fee,m,fn):
    years = m.days[(m.days >= "2021-01-11") & (m.days <= "2026-10-12")]
    out = []
    for arm in ("fixed_all","state","rolling","state_remove_opp","state_subset","rolling_remove_opp","rolling_subset"):
        grid = target_grid(m,scored,arm,seats)
        for year in years.year.unique():
            days = years[years.year==year]
            book,_,err = run_book(m,fn,grid,(days[0],days[-1],days[-1]),h,FEE[fee])
            assert days.equals(book.index)
            net = book.nav.iloc[-1]-1
            out.append(dict(family=family,h=h,seats=seats,fee=fee,clock="annual_cash_reset",year=year,segment=None,
                            start=days[0],end=days[-1],arm=arm,net=net,max_ledger_error=err))
    return out


def main():
    m,fn = market(False),kernel()
    records,quarterly,diagnostics,books = [],[],[],[]
    source = pd.read_csv(ROOT/"outputs/account_summary/annual.csv",dtype={"pool":str})
    for family,h,seats,fee in CASES:
        scored,obs,qs,ic = score_case(family,h,seats,fee,m.days)
        records.extend(obs)
        quarterly.extend(qs)
        diagnostics.extend(ic)
        books.extend(book_years(scored,family,h,seats,fee,m,fn))
        match = source[(source.family==family)&(source.pool=="300")&(source.hold==h)&(source.signal_h==h)&
                       (source.seats==seats)&(source.fee_scheme==fee)&(source.segment!=2025)&
                       source.arm.isin(["fixed_all","state","rolling"])]
        books.extend(dict(family=family,h=h,seats=seats,fee=fee,clock="original_segment",year=r.year,segment=r.segment,
                          start=pd.Timestamp(r.start),end=pd.Timestamp(r.end),arm=r.arm,net=r.net) for r in match.itertuples())
    audit = pd.DataFrame(records)
    q = pd.DataFrame(quarterly)
    subset = audit.assign(subset_has_opposed=audit.subset_opposed.gt(0))
    checks = subset.groupby(["family","h","arm"]).agg(
        days=("signal_date","size"),active=("active","mean"),opposed=("opposed","mean"),
        opposed_abs_coef_share=("opposed_abs_coef_share","mean"),subset_opposed=("subset_opposed","mean"),
        subset_has_opposed_fraction=("subset_has_opposed","mean"),changed_coef_sign=("changed_coef_sign","mean"),
        overlap_between_state_and_rolling=("common_factors","mean"),max_disjoint_neighbors_mean=("max_disjoint_neighbors","mean"),
        max_disjoint_neighbors_min=("max_disjoint_neighbors","min"),max_disjoint_neighbors_max=("max_disjoint_neighbors","max"),
        top_overlap_remove=("top_overlap_remove","mean"),top_overlap_subset=("top_overlap_subset","mean")
    ).reset_index().merge(q.groupby(["family","h"]).agg(quarters=("quarter","size"),
             candidate_opposed=("opposed","mean"),candidate_opposed_abs_coef_share=("opposed_abs_coef_share","mean")).reset_index())
    checks.to_csv(HERE/"mask_checks.csv",index=False)
    q.to_csv(HERE/"mask_quarter_signs.csv",index=False)
    frame = pd.DataFrame(diagnostics)
    key=["family","h","score"]
    tables = []
    for label,group in [("all",frame),*frame.groupby(frame.signal_date.dt.year)]:
        summary = group.groupby(key,as_index=False).agg(mean=("rankic","mean"),count=("rankic","count"))
        tables.append(summary.assign(signal_year=label))
    combined=pd.concat(tables,ignore_index=True)
    combined.to_csv(HERE/"mask_rankic.csv",index=False)
    result=pd.DataFrame(books)
    independent=pd.read_csv(ROOT/"extensions/annual_reset_alpha101_h5/accounts.csv")
    for arm in ["rolling","state"]:
        rebuilt=result.query("family=='alpha101' and clock=='annual_cash_reset' and arm==@arm").sort_values("year")
        ref=independent[independent.arm==arm].sort_values("year")
        np.testing.assert_allclose(rebuilt.net,ref.net,atol=1e-11)
    result.to_csv(HERE/"mask_accounts.csv",index=False)


if __name__=="__main__":
    main()

"""Rescore two quarterly folds from frozen features and matured state ICs; rank the joint universe anew."""
from env54 import *
from checks54 import september_rank_parity
from models47 import predict

KEY=["signal_date","instrument","entry_idx"]
def h5_scores(feats,states,ic,maturity,folds):
    rows=[]; selections=[]
    valid=ic.notna().any(axis=1)
    state=states.iloc[:,:4].reindex(ic.index)
    supported=state.notna().all(axis=1)&(state.index>="2018-04-23")
    for date,g in feats.groupby("signal_date",sort=True):
        q=date.to_period("Q")
        fold=folds.loc[str(q)]
        cols=list(fold.candidates)
        train=valid&maturity.lt(q.start_time)
        scale=state.loc[train&supported].std(ddof=0)
        domain=ic.index[valid&maturity.le(date)][-60:]
        domain=domain[supported.reindex(domain)]
        selected=np.arange(10)
        if len(domain)>=30 and state.loc[date].notna().all():
            distance=((state.loc[domain]-state.loc[date])/scale.where(scale>1e-12,1.)).pow(2).sum(axis=1)
            chosen=domain[np.argsort(distance.to_numpy(),kind="stable")[:30]]
            signed=ic.loc[chosen,cols].mean().to_numpy()*np.sign(ic.loc[train,cols].mean().to_numpy())
            selected=np.sort(np.argsort(-np.nan_to_num(signed,nan=-np.inf),kind="stable")[:10])
            assert maturity.loc[chosen].max()<=date
        raw=g[cols].to_numpy(float)
        clip=np.clip(raw,*np.nanquantile(raw,[.01,.99],axis=0));sd=np.nanstd(clip,axis=0,ddof=1)
        z=np.nan_to_num((clip-np.nanmean(clip,axis=0))/np.where(sd>0,sd,np.nan)).astype("f4")
        rows.append(g[KEY].assign(score=(z-fold.center)[:,selected]@fold.coefficients[selected]+fold.target_mean))
        selections.append(dict(date=date,quarter=str(q),factors=" ".join(np.array(cols)[selected])))
    return pd.concat(rows),selections

def rank_pool(ridge,h5,liq):
    both=ridge.merge(h5,on=KEY,validate="1:1").dropna(subset=["A","score"])
    both=both.merge(liq,on=KEY[:2],how="left",validate="1:1")
    for col,r in (("A","r"),("score","q")):
        both=both.sort_values(["entry_idx",col,"instrument"],ascending=[True,False,False])
        both[r]=both.groupby("entry_idx").cumcount()+1
    for col,tag in (("amihud20_raw","ami"),("adv20_raw","adv")):
        x=both[col].where(np.isfinite(both[col]))
        if tag=="adv":x=1/x.where(x>0)
        groups=x.groupby(both.entry_idx)
        both[tag+"_ok"]=(groups.transform("count")>=30)&(3*groups.rank()<=2*groups.transform("count"))
    return both

def main():
    e44=next(ROOT.parent.glob("44_*"))/"outputs"
    rfile=e44/"features/r78/300.parquet";afile=e44/"features/alpha101/300.parquet"
    model=json.loads((ROOT/CFG["sources"]["ridge_frozen_weights"]).read_text())["A"]
    filters=[("signal_date",">=",pd.Timestamp("2026-09-01")),("signal_date","<=",pd.Timestamp("2026-10-09"))]
    features=pd.read_parquet(rfile,columns=KEY+model["columns"],filters=filters)
    folds=pd.read_parquet(ROOT/CFG["sources"]["h5_frozen_weights"]).set_index("quarter")
    names=sorted(set(folds.at["2026Q3","candidates"])|set(folds.at["2026Q4","candidates"]))
    feats=pd.read_parquet(afile,columns=KEY[:2]+names,filters=filters)
    feats=features[KEY].merge(feats,on=KEY[:2],validate="1:1").sort_values(KEY[:2])
    states=pd.read_parquet(e44/"features/r78/states.parquet")
    ic=pd.read_parquet(e44/"signals/alpha101/h5/daily_training_factor_ic.parquet")
    maturity=pd.read_parquet(rfile,columns=["signal_date","m5"]).groupby("signal_date").m5.first().reindex(ic.index)
    hs,sels=h5_scores(feats,states,ic,maturity,folds)
    r=features[KEY].assign(A=predict(features[model["columns"]],model))
    e47=next(ROOT.parent.glob("47_*"))/"execution_r2/results"
    liq=pd.read_parquet(e47/"f0_300_daily.parquet",columns=KEY[:2]+["amihud20_raw","adv20_raw"],filters=filters)
    result=rank_pool(r,hs,liq)
    base=pd.read_parquet(ROOT/CFG["sources"]["joint_universe"],filters=filters)
    status,counts,diffs=september_rank_parity(base,result,CFG)
    hsref=pd.read_parquet(ROOT/CFG["sources"]["h5_ranks"],filters=filters,columns=KEY+["score"])
    check=hs.merge(hsref,on=KEY,validate="1:1",suffixes=("_new","_old"))
    rr=base[KEY+["A"]].merge(r,on=KEY,validate="1:1",suffixes=("_old","_new"))
    checks=[]
    for q,g in check.groupby(check.signal_date.dt.to_period("Q")):
        checks.append(dict(model="H5",quarter=str(q),n=len(g),dates=g.signal_date.nunique(),max_score_error=(g.score_new-g.score_old).abs().max()))
    checks.append(dict(model="Ridge",quarter="2026Q3",n=len(rr),dates=rr.signal_date.nunique(),max_score_error=(rr.A_old-rr.A_new).abs().max()))
    assert max(c["max_score_error"] for c in checks)<1e-10
    parquet("rank_overlap_rebuilt",result);csv("rank_overlap_differences",diffs);csv("overlap_score_checks",checks);csv("overlap_factor_selection",sels)
    jsonout(OUT/"september_parity.json",dict(status=status,**counts))
    print(status,counts,checks)
if __name__=="__main__": main()

"""Apply the frozen Q3 Ridge A and Q4 H5 models to the full common pool after exact overlap."""
from extended_market import *
from rank_overlap import h5_scores,rank_pool,KEY
from models47 import predict
from inspect import getfile
def main():
    sys.path.insert(0,str(E46/"code"))
    import forward_features
    from signal_engine import daily_ic_and_target
    start=pd.Timestamp("2026-10-08"); bridge=pd.Timestamp("2026-10-09")
    idx=days()
    prep=DEST/"source_compatible/forward/preparation"/SIGNAL
    e44=next(ROOT.parent.glob("44_*/outputs"));folds=pd.read_parquet(ROOT/CFG["sources"]["h5_frozen_weights"]).set_index("quarter")
    params=json.loads((ROOT/CFG["sources"]["ridge_frozen_weights"]).read_text())["A"];cols=folds.loc["2026Q4","candidates"].tolist()
    files=[p for p in sorted(prep.glob("*")) if p.is_file()]+[EXT/"liquidity.parquet",EXT/"liquidity_overlap.csv",EXT/"native_extension_market.pkl.gz",
            ROOT/CFG["sources"]["ridge_frozen_weights"],ROOT/CFG["sources"]["h5_frozen_weights"],RUN/"seals/history_A.json",RUN/"seals/feature_inputs.json",RUN/"seals/scoring_inputs.json",
            OUT/"september_parity.json",OUT/"overlap_score_checks.csv",RUN/"code/rank_overlap.py",Path(__file__),Path(getfile(daily_ic_and_target))]
    seal=dict(files={str(p.resolve().relative_to(ROOT.parent)):digest(p) for p in files},ridge="2026Q3 A fixed transfer",h5="2026Q4 fold with matured neighbors")
    sf=RUN/"seals/scoring_inputs_v2.json"
    if sf.exists():assert json.loads(sf.read_text())==seal
    else:jsonout(sf,seal)
    assert json.loads((OUT/"september_parity.json").read_text())["status"]=="PASS"
    r=pd.read_parquet(prep/"r78.parquet").sort_values(KEY[:2]);feat=pd.read_parquet(prep/"alpha101.parquet").sort_values(KEY[:2])
    # October 8 already has frozen features and H5 scores; the missing joint entry is October 9.
    subset=[("signal_date","=",start)]
    keys=KEY[:2]
    r0=pd.read_parquet(e44/"features/r78/300.parquet",columns=list(r.columns),filters=subset)
    f0=pd.read_parquet(e44/"features/alpha101/300.parquet",columns=feat.columns.tolist(),filters=subset)
    r=pd.concat([r0,r],ignore_index=True).sort_values(keys);feat=pd.concat([f0,feat],ignore_index=True).sort_values(keys)
    for df in (r,feat):
        df["entry_idx"]=idx.get_indexer(df.signal_date)+1;assert df.entry_idx.min()>0
    assert r[KEY].equals(feat[KEY]) or np.array_equal(r[KEY].values,feat[KEY].values)
    opens=pd.read_parquet(prep/"label_opens.parquet");state=pd.read_parquet(prep/"states.parquet")
    base=e44/"features/alpha101/300.parquet"
    facts=pd.read_parquet(base,columns=KEY[:2]+cols,filters=[("signal_date",">=",pd.Timestamp("2026-07-01"))])
    facts=pd.concat([facts[facts.signal_date<start],feat[KEY[:2]+cols]],ignore_index=True).sort_values(KEY[:2])
    p=opens.index.get_indexer(facts.signal_date);j=opens.columns.get_indexer(facts.instrument);assert min(p)>=0 and min(j)>=0
    eligible=p+6<len(opens);mature=facts.loc[eligible].copy();x=opens.to_numpy()
    mature["h5"]=x[p[eligible]+6,j[eligible]]/x[p[eligible]+1,j[eligible]]-1
    ric,_=daily_ic_and_target(mature,cols,5)
    old=pd.read_parquet(e44/"signals/alpha101/h5/daily_training_factor_ic.parquet")
    om=pd.read_parquet(e44/"features/r78/300.parquet",columns=["signal_date","m5"]).groupby("signal_date").m5.first().reindex(old.index)
    # Grow only ICs whose label had not matured in the archived matrix.
    last_old=om.dropna().index.max();newdates=ric.index[ric.index>last_old]
    ic=pd.concat([old.loc[old.index<=last_old,cols],ric.loc[newdates]])
    mat=pd.concat([om.loc[om.index<=last_old],pd.Series(opens.index[opens.index.get_indexer(newdates)+6],index=newdates)])
    orig=old.loc[old.index.intersection(ric.index),cols];cmp=ric.reindex(orig.index)
    use=orig.index[(orig.index>="2026-08-01")&(orig.index<=last_old)]
    np.testing.assert_allclose(orig.loc[use],cmp.loc[use],atol=1e-8,rtol=0,equal_nan=True)
    h,sel=h5_scores(feat,state,ic,mat,folds)
    rr=r[KEY].assign(A=predict(r[params["columns"]],params))
    oldh=pd.read_parquet(ROOT/CFG["sources"]["h5_ranks"],columns=KEY+["score"],filters=[("signal_date",">=",start)])
    check=oldh.merge(h,on=KEY,suffixes=("_sealed","_new"),validate="1:1");assert len(check)==len(oldh)
    np.testing.assert_allclose(check.score_sealed,check.score_new,atol=1e-10,rtol=0)
    ranks=rank_pool(rr,h,pd.read_parquet(EXT/"liquidity.parquet"))
    assert set(ranks.signal_date)==set(idx[(idx>=start)&(idx<=pd.Timestamp(SIGNAL))])
    assert (ranks.groupby("signal_date")[["ami_ok","adv_ok"]].sum()>=30).all().all()
    ranks.to_parquet(EXT/"frozen_ranks.parquet",index=False,compression="zstd")
    pd.DataFrame(sel).to_csv(EXT/"selected_factors.csv",index=False)
    cov=ranks.groupby("signal_date").agg(rows=("r","size"),eligible_ami=("ami_ok","sum"),eligible_adv=("adv_ok","sum")).reset_index()
    cov.to_csv(EXT/"ranking_coverage.csv",index=False)
    check.to_parquet(EXT/"h5_q4_overlap.parquet",index=False)
    print("extended ranks",len(ranks),len(cov),"days; H5 sealed overlap",len(check),"dates",check.signal_date.nunique(),flush=True)
if __name__=="__main__":main()

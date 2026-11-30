"""Reference checks on actual stock rows and future-truncation checks on every expression."""
import json
import numpy as np
import pandas as pd
from formula_engine import Engine
from materialize import PRIVATE, OUT, PAPER, substitutions


def verify():
    rng=np.random.default_rng(4401)
    t=pd.bdate_range("2017-01-01",periods=385)
    cols=pd.Index(list("ABCDEFGHIJKL"))
    dim=len(t),len(cols)
    def frame(vals): return pd.DataFrame(vals,index=t,columns=cols)
    c=frame(np.exp(np.cumsum(rng.normal(0,.015,dim),axis=0))*20)
    o=c*frame(rng.uniform(.98,1.02,dim));h=np.maximum(c,o)*1.03;l=np.minimum(c,o)*.97
    v=frame(rng.uniform(1e4,1e6,dim)); val=c*v*frame(rng.uniform(.999,1.001,dim))
    data=dict(close=c,open=o,high=h,low=l,volume=v,money=val,vwap=val/v,returns=c.pct_change(fill_method=None),cap=c*v*7)
    data.update({"indclass."+label:frame(np.tile(np.arange(dim[1])//width,(dim[0],1))) for label,width in [("sector",6),("industry",4),("subindustry",3)]})
    member=frame(rng.uniform(0,1,dim)>.02)
    # Missing fields near the evaluation endpoint also exercise strict-window propagation.
    data["vwap"].iloc[305,2]=np.nan
    cut=343
    whole=Engine(data,member); subset=Engine({k:x.iloc[:cut] for k,x in data.items()},member.iloc[:cut])
    for n,f in PAPER.items():
        np.testing.assert_allclose(whole.eval(f).iloc[:cut],subset.eval(f),equal_nan=True,err_msg=n,rtol=1e-8,atol=1e-9)
    bar_files={k:pd.read_parquet(PRIVATE/(k+".parquet")) for k in ["open","close","low","high","volume","money","daily_members"]}
    mem=bar_files["daily_members"]
    d=pd.read_parquet(OUT/"300.parquet",columns=["signal_date","instrument","alpha006","alpha033","alpha041","alpha101"])
    o,c,l,h,v,m=[bar_files[k] for k in ["open","close","low","high","volume","money"]]
    hand={"alpha033":(o/c-1).where(mem).rank(axis=1,pct=True),
          "alpha041":np.sqrt(h*l)-m/v.where(v>0),
          "alpha101":(c-o)/((h-l)+.001)}
    sample=d.sample(5000,random_state=4401)
    ix=c.index.get_indexer(sample.signal_date);jx=c.columns.get_indexer(sample.instrument)
    errors={}
    for name,f in hand.items():
        ref=f.to_numpy()[ix,jx];obs=sample[name].to_numpy()
        np.testing.assert_allclose(obs,ref,rtol=1e-6,atol=1e-6,equal_nan=True)
        errors[name]=float(np.nanmax(abs(obs-ref)))
    # Independent scalar Pearson calculation on 100 nonconstant complete raw bar windows.
    pearson=[]
    for row,i,j in zip(sample.itertuples(),ix,jx):
        if len(pearson)>=100: break
        x=o.iloc[i-9:i+1,j].to_numpy();y=v.iloc[i-9:i+1,j].to_numpy()
        if np.isfinite(x).all() and np.isfinite(y).all() and min(np.ptp(x),np.ptp(y),y.min())>0:
            ref=-np.corrcoef(x,y)[0,1]
            np.testing.assert_allclose(ref,row.alpha006,rtol=1e-6,atol=1e-6)
            pearson.append(abs(ref-row.alpha006))
    errors["alpha006"]=max(pearson)
    # Trace alpha096 on actual CSI300 keys so that all-missing is explained by a concrete nested step.
    real=Engine(dict(close=c,volume=v.where(v>0),money=m.where(m>0),vwap=m/v.where(v>0)),mem)
    a="correlation(ts_rank(close,7.45404),ts_rank(adv60,4.13242),3.65459)"
    b=f"ts_argmax({a},12.6556)"
    d2=f"decay_linear({b},14.0365)"
    right=f"ts_rank({d2},13.4143)"
    left="ts_rank(decay_linear(correlation(rank(vwap),rank(volume),3.83878),4.16783),8.38151)"
    all_ix=c.index.get_indexer(d.signal_date); all_jx=c.columns.get_indexer(d.instrument)
    stages=[]
    for label,expr in [("left_branch",left),("right_corr",a),("right_argmax",b),
                       ("right_decay",d2),("right_rank",right),("combined",PAPER["alpha096"])]:
        arr=real.eval(expr).to_numpy()[all_ix,all_jx]
        stages.append(dict(stage=label,formula=expr,finite=int(np.isfinite(arr).sum()),eligible=len(arr)))
    pd.DataFrame(stages).to_csv(OUT/"alpha096_window_trace.csv",index=False)
    info={}
    for pool in ["300","800","800ex300"]:
        fp=OUT/f"registry_{pool}.csv"
        table=pd.read_csv(fp)
        assert table.substitutions.equals(table.fields.map(substitutions)), fp
        np.testing.assert_array_equal(table.status,np.where(table.finite_rows==0,"NO_FINITE_COMPLETE_WINDOWS","COMPUTED"))
        info[pool]=dict(rows=int(table.eligibility_rows.iloc[0]),nonempty=int(table.finite_rows.gt(0).sum()),
                        median_coverage=float(table.coverage.median()),zero_coverage=table.loc[table.finite_rows.eq(0),"factor"].tolist())
    doc=dict(all_101_prefix_invariance=True,independent_sample_seed=4401,comparison_rows=5000,
             independent_pearson_windows=len(pearson),max_abs_error=errors,pools=info)
    (OUT/"verification.json").write_text(json.dumps(doc,indent=2)+"\n")
    print(doc)


if __name__=="__main__": verify()

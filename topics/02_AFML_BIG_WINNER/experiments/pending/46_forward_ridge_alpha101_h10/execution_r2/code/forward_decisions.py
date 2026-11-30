"""Create local inception plans only; an independently signed, timely receipt is required to launch."""
from context46 import *
import hashlib,json
from datetime import datetime,timezone,timedelta
import gzip
from equity46 import book43
from scores46 import neighbors
from signal_engine import daily_ic_and_target
from prepare_signals import COLS


def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def alpha(signal,dst):
    obs=pd.read_parquet(dst/'alpha101.parquet')
    today=obs[obs.signal_date.eq(signal)].sort_values('instrument').copy()
    assert len(today) and today.instrument.is_unique
    opens=pd.read_parquet(dst/'label_opens.parquet')
    state=pd.read_parquet(dst/'states.parquet')
    history=E44/'outputs/features/alpha101/300.parquet'
    q=signal.to_period('Q')
    results={};params={}
    for h in [5,10]:
        row=pd.read_parquet(RESULT/f'folds_h{h}.parquet').set_index('quarter').loc[str(q)]
        cand=list(row.candidates)
        filt=[('signal_date','>=',pd.Timestamp('2026-08-01'))]
        facts=pd.read_parquet(history,columns=['signal_date','instrument',*cand],filters=filt)
        last=facts.signal_date.max()
        facts=pd.concat([facts,obs.loc[obs.signal_date>last,['signal_date','instrument',*cand]]],ignore_index=True)
        pos=opens.index.get_indexer(facts.signal_date)
        sec=opens.columns.get_indexer(facts.instrument)
        assert min(pos)>=0 and min(sec)>=0
        mature=facts[pos+h+1<len(opens)].copy()
        p=opens.index.get_indexer(mature.signal_date);j=opens.columns.get_indexer(mature.instrument)
        a=opens.to_numpy()
        mature[f'h{h}']=a[p+h+1,j]/a[p+1,j]-1
        mature=mature.sort_values(['signal_date','instrument']).reset_index(drop=True)
        ric,_=daily_ic_and_target(mature,cand,h)
        old=pd.read_parquet(E44/f'outputs/signals/alpha101/h{h}/daily_training_factor_ic.parquet')
        oldm=pd.read_parquet(E44/'outputs/features/r78/300.parquet',columns=['signal_date',f'm{h}']).groupby('signal_date').first().iloc[:,0].reindex(old.index)
        valid=old.notna().any(axis=1)
        hist=old.loc[oldm.lt(q.start_time)&valid,cand].mean()
        quarter=state.reindex(old.index)[state.columns[:4]]
        support=np.isfinite(quarter).all(axis=1)&(quarter.index>='2018-04-23')&valid&oldm.lt(q.start_time)
        full=valid & oldm.lt(q.start_time)
        raw=today[cand].to_numpy(float)
        clipped=np.clip(raw,*np.nanquantile(raw,[.01,.99],axis=0))
        sd=np.nanstd(clipped,axis=0,ddof=1)
        z=np.nan_to_num((clipped-np.nanmean(clipped,axis=0))/np.where(sd>0,sd,np.nan)).astype('f4')
        recent=ric.dropna(how='all').tail(60)
        assert len(recent)==60
        matured=opens.index[opens.index.get_indexer(recent.index)+h+1]
        assert max(matured)<=signal
        for arm,mask in [(f'B10_H{h}_T{10 if h==5 else 30}',support)]+([('C1_H5_ref',full)] if h==5 else []):
            scale=quarter[mask].std(ddof=0)
            mean=quarter[mask].mean()
            coords=(state.loc[recent.index.tolist()+[signal]]-mean)/scale.where(scale>1e-12,1.)
            v=coords.to_numpy()
            ids=neighbors(v,len(v)-1,np.flatnonzero(np.isfinite(v[:-1]).all(axis=1)))
            selected=np.arange(10)
            if len(ids):
                signed=recent.iloc[ids].mean().to_numpy()*np.sign(hist.to_numpy())
                selected=np.sort(np.argsort(-np.nan_to_num(signed,nan=-np.inf),kind='stable')[:10])
            values=(z-row.center)[:,selected]@row.coefficients[selected]+row.target_mean
            results[arm]=pd.Series(values,index=today.instrument)
            params[arm]=dict(candidates=cand,center=row.center.tolist(),coef=row.coefficients.tolist(),target_mean=row.target_mean,
                    latest_training_maturity=str(row.latest_maturity),neighbors=recent.index[ids].astype(str).tolist(),
                    neighbor_maturities=matured[ids].astype(str).tolist(),factors=np.asarray(cand)[selected].tolist(),
                    state_mean=mean.to_dict(),state_sd=scale.to_dict(),direction=np.sign(hist).to_dict())
    return results,params


def run(signal):
    dst=RUN/'forward/preparation'/str(signal.date())
    features=pd.read_parquet(dst/'r78.parquet')
    latest=features[features.signal_date==signal].set_index('instrument')
    q=signal.to_period('Q')
    ci=book43.ci
    train=ci.prepare()
    fit=train[train.h10_mature.lt(q.start_time)].sort_values(['signal_date','h10','instrument'])
    prior=q-1
    verify=ci.ridge(train[train.h10_mature.lt(prior.start_time)].sort_values(['signal_date','h10','instrument']),COLS,'target_rank')
    ref=json.loads((ci.LINEAR/f'models/{prior}.json').read_text())['baseline']
    np.testing.assert_allclose(ci.predict(latest[COLS],verify),ci.predict(latest[COLS],ref),atol=1e-10,rtol=0)
    model=ci.ridge(fit,COLS,'target_rank')
    ridge=pd.Series(ci.predict(latest[COLS],model),index=latest.index)
    rankings,params=alpha(signal,dst)
    rankings['Ridge']=ridge
    params['Ridge']=dict(model=model,train_rows=len(fit),max_maturity=str(fit.h10_mature.max()))
    (dst/'models.json').write_text(json.dumps(params,indent=1))
    ranks=pd.DataFrame(rankings)
    assert np.isfinite(ranks).all().all()
    ranks.to_csv(dst/'scores.csv',float_format='%.17g')
    inventory={};targets=[]
    for name,col,h,k in [('R0','Ridge',10,len(ridge)//10),('Rbuf','Ridge',10,len(ridge)//10),('Rbridge','Ridge',10,len(ridge)//10),
        ('B10_H5_T10_ref','B10_H5_T10',5,10),('B10_H10_T30','B10_H10_T30',10,30),('C1_H5_ref','C1_H5_ref',5,10)]:
        ordered=ranks[col].sort_index(ascending=False).sort_values(ascending=False,kind='stable')
        inventory[name]=dict(sleeve_cash=[1/h]*h,positions=[],nav=1,active_sleeve=0)
        targets.extend(dict(arm=name,rank=i+1,instrument=s,selected=i<k,denom=k,sleeves=h,hold=h,active_sleeve=0)
                       for i,s in enumerate(ordered.index))
    pd.DataFrame(targets).to_csv(dst/'targets.csv',index=False)
    (dst/'inventory.json').write_text(json.dumps(inventory,indent=1))
    decision=dict(asof=str(signal.date()),first_entry_only=True,arms=list(inventory),fees_bp=[10,20],
        orders='Phase zero only. Evaluate the frozen kernel with the sealed ranks and budget at the entry open; condition on opening buy/sell flags, preserve blocked cash, no substitutes.',
        mixes={'mix_H5':{'Rbuf':.7,'B10_H5_T10_ref':.3},'mix_H10':{'Rbuf':.7,'B10_H10_T30':.3}},
        order_targets_sha256=digest(dst/'targets.csv'),prior_receipt_sha256=None,
        portfolio_type='research paper ledger',per_arm={n:dict(engine=('legacy' if n in ['R0','Rbuf','C1_H5_ref'] else 'exact_inventory'),
            buffer=('ceil(1.35*K)' if n in ['Rbuf','Rbridge'] else '15pct_of_N_with_K_floor' if n.startswith('B10') else 'none'),
            project_fee_bp=[10,20],sensitivity_fee_bp=([10,10] if n in ['C1_H5_ref','B10_H10_T30','B10_H5_T10_ref'] else None),
            future_cash_only_until_scheduled_phase=True) for n in inventory},
        due_rule='Due at entry plus hold trading sessions. For a missing future seal no discretionary refill or renewal; try scheduled exits at permitted opens, retry sell-blocked lots and retain the cash.',
        mixture='Independent initial allocations. Keep both internal-cross and no-cross books with no inter-leg capital rebalancing.')
    (dst/'order_plan.json').write_text(json.dumps(decision,indent=1))
    print(len(ranks),list(inventory))


if __name__=='__main__':
    run(pd.Timestamp(sys.argv[1]))

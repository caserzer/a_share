from common import *
from signal_engine import panel
from gate import gate_series
import json,warnings

def build():
    m=market(False); f,cols=panel('alpha101','300',5)
    frozen=pd.read_parquet(SRC/'300.parquet').set_index(['signal_date','instrument'])
    mods=json.loads((SRC/'models.json').read_text())
    masks=pd.read_parquet(SRC/'masks.parquet').set_index('signal_date')
    ic=pd.read_parquet(SRC/'daily_training_factor_ic.parquet')
    dates=ic.index; values=ic[cols].to_numpy(); usable=np.isfinite(values).any(axis=1)
    mat=f.groupby('signal_date').m5.first().loc[dates]
    entries=m.days.get_indexer(dates)+1
    states=pd.read_parquet(EP/'outputs/features/r78/states.parquet').iloc[:,:4].reindex(dates)
    extended=pd.read_parquet(next(ROOT.parent.glob('42_*/state/results/states.parquet'))).set_index('signal_date').reindex(dates)
    payoff={}
    for scheme in ('zero','paper','project'):
        a=np.load(OUT/f'local_{scheme}.npz')['books'][entries];r=a[:,:,1]/a[:,:,0]-1
        payoff[scheme]=r[:,:-2]-r[:,[-2]]
        if scheme=='paper':absolute=r[:,-1]
    y=f.groupby('signal_date').h5.rank()/(1+f.groupby('signal_date').h5.transform('count'))-.5
    z=np.zeros((len(f),len(cols)),dtype='float32')
    groups=f.groupby('signal_date').indices
    for t,ix in groups.items():
        raw=f.iloc[ix][cols].to_numpy(dtype=float)
        lo,hi=np.nanquantile(raw,[.01,.99],axis=0);clipped=np.clip(raw,lo,hi)
        sd=np.nanstd(clipped,axis=0,ddof=1)
        z[ix]=np.nan_to_num((clipped-np.nanmean(clipped,axis=0))/np.where(sd>0,sd,np.nan))
    audits=[]; outputs=[];dist_audit=[]; fit_audit=[]; factors_audit=[]; c_audit=[]; gate_audit=[]
    for q,block in masks.groupby('quarter'):
        model=mods[q]; cand=np.array(model['candidate']); names=np.array(cols)[cand]
        direction=np.array(model['sign'])[cand]; beta=np.array(model['candidate_coef'])[cand]
        static=np.arange(10); sides=2*cand+(direction<0)
        fit=f.m5.lt(pd.Period(q).start_time)&y.notna()
        x=z[fit][:,cand].astype(float);yc=y[fit].to_numpy(); center=x.mean(axis=0);x-=center
        c1=np.linalg.solve(x.T@x+10*np.eye(len(cand)),x.T@(yc-yc.mean()))
        mature=mat.lt(pd.Period(q).start_time).to_numpy()&usable
        specs={}
        for k,col in enumerate([None,'Z3','Z2','Z4'],1):
            v=states.to_numpy() if col is None else np.column_stack([states,extended[col]])
            complete=np.isfinite(v).all(axis=1);fitdays=mature&complete
            std=v[fitdays].std(axis=0); norm=(v-v[fitdays].mean(axis=0))/np.where(std>1e-12,std,1)
            metric=norm.copy()
            if col:
                design=np.column_stack([np.ones(len(v)),norm[:,:4]])
                coeff=np.linalg.lstsq(design[fitdays],norm[fitdays,4],rcond=1e-12)[0]
                metric[:,4]-=design@coeff
                fit_audit.append(dict(quarter=q,state=col,days=fitdays.sum(),first=dates[fitdays][0],coef=coeff.tolist(),residual_sd=metric[fitdays,4].std(),corr=np.corrcoef(v[fitdays].T)[-1,:4].tolist()))
            specs[k]=(complete,norm,metric)
        for t,row in block.iterrows():
            ix=groups[t]; g=f.iloc[ix];j=dates.get_loc(t)
            raw=g[names].to_numpy(float)
            standard=(np.where(np.isfinite(raw),raw,np.array(model['median'])[cand])-np.array(model['mean'])[cand])/np.array(model['sd'])[cand]
            part=standard*beta
            out=g[['signal_date','instrument','entry_idx']].copy()
            orig=frozen.loc[t].loc[g.instrument]
            for arm in ['state','rolling','fixed_all']:out[arm]=orig[arm].to_numpy()
            active=np.flatnonzero(np.isin(names,row.state))
            intercept=model['candidate_intercept']
            np.testing.assert_allclose(part[:,active].sum(axis=1)+intercept,out.state,atol=1e-10,rtol=0)
            out['C1']=(z[ix][:,cand][:,active]-center[active])@c1[active]+yc.mean()
            ranks=(g[names].rank()/(g[names].count()+1)-.5).fillna(0).to_numpy()[:,active]
            out['C2']=ranks@direction[active]/10
            if abs(beta[active]).sum()>0:
                out['C2_ref']=ranks@beta[active]/abs(beta[active]).sum()
            else:
                out['C2']=out.state;out['C2_ref']=out.state
            out['C3']=(out.state+out.fixed_all)/2
            for tag,contributions,weights in [
                ('C1',(z[ix][:,cand]-center)*c1,c1),
                ('C2',ranks*direction[active]/10,direction[active]/10),
                ('C2_ref',ranks*beta[active]/max(abs(beta[active]).sum(),1e-20),beta[active]/max(abs(beta[active]).sum(),1e-20)),
                ('C3',part*(.5+.5*np.isin(np.arange(len(cand)),active)),beta*(.5+.5*np.isin(np.arange(len(cand)),active)))]:
                picks=out.sort_values([tag,'instrument'],ascending=False).index[:10]
                ranks_ix=out.index.get_indexer(picks)
                which=np.arange(len(cand)) if tag=='C3' else active
                for pos,k in enumerate(which):
                    ci=k if tag in ('C1','C3') else pos
                    c_audit.append((t,tag,names[k],float(np.isfinite(raw[:,k]).mean()),float(weights[ci]),float(contributions[ranks_ix,ci].mean()),1. if tag=='C1' else np.nan))
            def score(tag,metric,ok):
                sel=np.argsort(-np.where(ok,metric,-np.inf),kind='stable')[:10] if ok.sum()>=10 else static
                out[tag]=part[:,np.sort(sel)].sum(axis=1)+intercept
                audits.append((t,tag,names[sel].tolist(),int(ok.sum()),bool(ok.sum()<10)))
            hist=dates.get_indexer(pd.to_datetime(row.history));neighbor=dates.get_indexer(pd.to_datetime(row.neighbors))
            assert min(hist)>=0 and min(neighbor)>=0 and mat.iloc[hist].max()<=t
            for suffix,hs in [('',neighbor),('_rolling',hist)]:
                inputs={'IC':values[np.ix_(hs,cand)]*direction}
                for fee in payoff: inputs[fee]=payoff[fee][np.ix_(hs,sides)]
                for joint in [False,True] if not suffix else [False]:
                    keys=['IC','zero','paper']+(['project'] if joint else [])
                    valid=np.logical_and.reduce([np.isfinite(inputs[key]) for key in keys]); n=valid.sum(axis=0)
                    tags={'IC':'A1_ref','zero':'A2_zero','paper':'A1'} if not joint else {'paper':'A2_paperbridge','project':'A2_project'}
                    for key,tag in tags.items():
                        metric=np.where(valid,inputs[key],0).sum(axis=0)/np.maximum(n,1)
                        threshold=30 if suffix else 15
                        score(tag+suffix,metric,n>=threshold)
                        for k in range(len(cand)):
                            factors_audit.append((t,tag+suffix,names[k],direction[k],int(n[k]),float(metric[k]) if n[k] else np.nan,n[k]>=threshold))
            gate=gate_series_cached[entries[j]]
            a=absolute[neighbor];out['gate_B2']=.5 if gate==.5 and np.isfinite(a).sum()>=15 and np.nanmean(a)<=0 else 1.
            gate_audit.append((t,gate,out.gate_B2.iloc[0],int(np.isfinite(a).sum()),np.nanmean(a)))
            past=np.flatnonzero(mat.le(t).to_numpy()&usable)
            for k,(complete,norm,metric) in specs.items():
                for domain in (['all','recent'] if k==1 else ['all']):
                    h=past if domain=='all' else past[-60:];h=h[complete[h]]
                    arms={'nearest':metric}
                    if k>1:arms.update(base=norm[:,:4],raw=norm)
                    for kind in [*arms,'random']:
                        tag=f'D{k}_{domain}_{kind}'
                        if not complete[j] or len(h)<30:
                            score(tag,np.zeros(len(cand)),np.zeros(len(cand),bool));continue
                        if kind=='random':
                            rng=np.random.default_rng(np.random.SeedSequence([4401,5,t.toordinal()]))
                            chosen=np.sort(rng.choice(h,30,replace=False));dist=None
                        else:
                            vec=arms[kind];d=((vec[h]-vec[j])**2).sum(axis=1)
                            sort=np.argsort(d,kind='stable')[:30];chosen=h[sort];dist=d[sort].tolist()
                        means=np.nanmean(values[np.ix_(chosen,cand)],axis=0)*direction
                        # EP44 sends missing ICs to the end, preserving candidate priority.
                        score(tag,np.nan_to_num(means,nan=-np.inf),np.ones(len(cand),bool))
                        dist_audit.append((t,tag,len(h),dates[chosen].strftime('%Y-%m-%d').tolist(),dist))
            outputs.append(out)
    pd.concat(outputs).to_parquet(OUT/'scores.parquet',index=False,compression='zstd')
    pd.DataFrame(audits,columns=['date','arm','factors','eligible','fallback']).to_parquet(OUT/'masks.parquet')
    pd.DataFrame(dist_audit,columns=['date','arm','domain_days','neighbors','distance2']).to_parquet(OUT/'neighbors.parquet')
    pd.DataFrame(factors_audit,columns=['date','arm','factor','direction','mature_pairs','mean','eligible']).to_parquet(OUT/'factor_metrics.parquet',index=False)
    pd.DataFrame(c_audit,columns=['date','arm','factor','observed_fraction','weight','top10_mean_contribution','panel_scale_override']).to_parquet(OUT/'C_contributions.parquet',index=False)
    pd.DataFrame(gate_audit,columns=['signal','B1','B2','mature_shadow_count','neighbor_shadow_return']).to_parquet(OUT/'gate_signals.parquet',index=False)
    pd.DataFrame(fit_audit).to_parquet(OUT/'state_fits.parquet')
if __name__=='__main__':
    warnings.filterwarnings('ignore',category=RuntimeWarning)
    gate_series_cached=gate_series(market(False));build()

from common import *
from books import windows
from gate import gate_series
from account_summary44 import total_return_indices
from account44 import kernel
import json

def audit():
    m=market(False);scores=pd.read_parquet(OUT/'scores.parquet'); masks=pd.read_parquet(OUT/'masks.parquet')
    orig=pd.read_parquet(SRC/'300.parquet'); base=OUT/'books'
    # Rebuild V0 score arithmetic for all scored arms, then check calendars and masks.
    from signal_engine import panel
    f,cols=panel('alpha101','300',5); models=json.loads((SRC/'models.json').read_text())
    parent_mask=pd.read_parquet(SRC/'masks.parquet').set_index('signal_date')
    assert parent_mask.history.map(len).eq(60).all() and parent_mask.neighbors.map(len).eq(30).all()
    e=orig.set_index(['signal_date','instrument']); grp=f.groupby('signal_date').indices; ve=[]
    for t,r in parent_mask.iterrows():
        g=f.iloc[grp[t]];model=models[r.quarter];ids=np.array(model['candidate']); names=np.array(cols)[ids]; x=g[names].to_numpy(float)
        v=(np.where(np.isfinite(x),x,np.array(model['median'])[ids])-np.array(model['mean'])[ids])/np.array(model['sd'])[ids]*np.array(model['candidate_coef'])[ids]
        ref=e.loc[t].loc[g.instrument]
        for arm in ['rolling','state','fixed_all']:
            mask=np.ones(len(ids),bool) if arm=='fixed_all' else np.isin(names,r[arm])
            err=np.max(abs(v[:,mask].sum(axis=1)+model['candidate_intercept']-ref[arm]))
            assert err<1e-10
            ve.append((t,arm,err))
    pd.DataFrame(ve,columns=['date','arm','max_error']).to_csv(OUT/'V0_score_checks.csv',index=False)
    # Use the archived native missing-mark diagnostic on each failed equal-weight local replay.
    grid=target_grid(m,f,'equal','Pool');fn=kernel();local=np.load(OUT/'local_paper.npz')['books'][:,-2];missing=[]
    for i in np.flatnonzero(np.isfinite(local[:,4])&~np.isfinite(local[:,0])):
        cut=int(local[i,4]);vals=np.full((11,len(FIELDS)),np.nan)
        replay_cut=fn(5,m.n,i-5,i+5,i+5,grid[0].shape[1],*[v.ctypes.data for v in (*grid,*m.planes)],len(m.planes[-1]),0,1,*FEE['paper'],vals.ctypes.data,b'',None,b'')
        assert replay_cut==cut
        lib=fn._objects['0']
        stock=lib.missing_stock44();mark=lib.missing_mark44()
        missing.append((m.days[i-1],m.days[i],m.days[i+5],m.days[cut],'preposition' if cut<i else 'measurement',m.symbols[stock],['unknown','open','close'][mark]))
    miss=pd.DataFrame(missing,columns=['signal','switch_open','terminal_open','first_failure','stage','stock','field'])
    assert len(miss)==10 and set(miss.stock)=={'SH600297'} and set(miss.field)=={'close'} and miss.stage.value_counts().eq(5).all()
    miss.to_csv(OUT/'local_missing.csv',index=False)
    ids=m.days.get_indexer(scores.signal_date.unique()); assert (ids>=0).all()
    # Mark missing individual labels after ranking.
    labels=orig[['signal_date','instrument','h_label','maturity']]
    selected=[];top={}
    for arm in ['state','rolling','A1','A1_ref','A2_paperbridge','A2_project','C1','C2','C2_ref','C3','fixed_all']:
        z=scores.sort_values(['signal_date',arm,'instrument'],ascending=[True,False,False]).groupby('signal_date').head(10)
        z=z[['signal_date','instrument',arm]].rename(columns={arm:'score'}).merge(labels,validate='1:1');z['rank']=z.groupby('signal_date').cumcount()+1
        top[arm]=z.groupby('signal_date').instrument.agg(set)
        selected.append(z.assign(arm=arm))
    pd.concat(selected).to_parquet(OUT/'top10_labels.parquet',index=False)
    mf=masks.pivot(index='date',columns='arm',values='factors');over=[]
    for a,b in [('A1','A1_ref'),('A2_project','A2_paperbridge'),('A2_paperbridge','A1'),('C1','state'),('C2','C2_ref'),('C3','state')]:
        for t in top[a].index:
            factor_overlap=len(set(mf.at[t,a])&set(mf.at[t,b])) if a in mf and b in mf else np.nan
            over.append((t,a,b,len(top[a][t]&top[b][t]),factor_overlap))
    pd.DataFrame(over,columns=['date','arm','control','stock_common_of10','factor_common_of10']).to_parquet(OUT/'top10_overlap.parquet',index=False)
    nd=pd.read_parquet(OUT/'neighbors.parquet');nd['nonoverlap_H5']=0;nd['oldest_sessions']=0;nd['median_age_sessions']=0.;nd['base_neighbors_replaced']=np.nan
    reference={(r.date,r.arm):set(r.neighbors) for r in nd.itertuples() if r.arm.endswith('_base')}
    for r in nd.itertuples():
        chosen=np.sort(m.days.get_indexer(pd.to_datetime(r.neighbors)));pos=m.days.get_loc(r.date);assert chosen[0]>=0 and chosen[-1]+6<=pos
        end=-100;distinct=0
        for i in chosen:
            if i>=end:distinct+=1;end=i+5
        nd.loc[r.Index,['nonoverlap_H5','oldest_sessions','median_age_sessions']]=[distinct,pos-chosen[0],pos-np.median(chosen)]
        b=reference.get((r.date,r.arm.split('_')[0]+'_all_base'))
        if b:nd.at[r.Index,'base_neighbors_replaced']=30-len(b&set(r.neighbors))
    nd.drop(columns=['neighbors','distance2']).to_parquet(OUT/'neighbor_coverage.parquet',index=False)
    # Index exposure uses paired close-to-close daily returns, with the settlement open excluded.
    idx=total_return_indices()['300'];risk=[]
    for arm in ['state','A1','A1_ref','B1','AB1','ABE1','B2','E1']:
        for name,start,end in windows(m):
            d=pd.read_parquet(base/arm/'paper'/f'{name}.parquet');nav=d.nav
            if nav.index[-1]==pd.Timestamp(end):nav=nav.iloc[:-1]
            z=pd.concat([nav.pct_change().rename('y'),idx.pct_change().rename('x')],axis=1,join='inner').dropna()
            risk.append((arm,name,len(z),z.y.cov(z.x)/z.x.var(),z.x.corr(z.y),z.loc[z.x>0,'y'].mean()/z.loc[z.x>0,'x'].mean(),z.loc[z.x<0,'y'].mean()/z.loc[z.x<0,'x'].mean()))
    pd.DataFrame(risk,columns=['arm','window','returns','beta','correlation','up_capture','down_capture']).to_csv(OUT/'market_exposure.csv',index=False)
    # Track buffer substitutions, subsequent H5 labels and residual holdings on a comparable decision clock.
    switches=[]
    lookup=orig.set_index(['entry_idx','instrument']).h_label
    for arm,basearm in [('E1','E_ref'),('ABE1','ABE_ref')]:
        for name,start,end in windows(m)[:2]:
            a=m.days.get_loc(start)
            def targets(arm):
                tr=pd.read_parquet(base/arm/'paper'/f'{name}_orders.parquet')
                return tr[(tr.phase==(tr.day-a)%5)&(tr.target>0)].groupby('day').stock.agg(set)
            buffered=targets(arm);exact=targets(basearm)
            for i in exact.index.intersection(buffered.index):
                for role,sw in [('displaced',exact[i]-buffered[i]),('retained',buffered[i]-exact[i])]:
                    for sid in sorted(sw):
                        sym=m.symbols[sid]; switches.append((arm,name,m.days[i],role,sym,lookup.get((i,sym),np.nan)))
    pd.DataFrame(switches,columns=['arm','window','entry','selection','instrument','unadjusted_for_fees_h5_label']).to_parquet(OUT/'buffer_switches.parquet',index=False)
if __name__=='__main__':audit()

from context46 import *
from equity46 import ARMS
from account44 import kernel,run_book
from account_summary44 import period,total_return_indices
from statistics46 import contrasts
import json


def run():
    m=market(False)
    results=pd.read_csv(RESULT/'periods.csv',dtype={'scope':str})
    baseline={}
    fn=kernel()
    f=pd.read_parquet(RESULT/'scores_h5.parquet',columns=['signal_date','entry_idx','instrument'])
    grid=target_grid(m,f,'equal','Pool')
    idx=full_index()
    for scope,st,en in windows(m):
        for fee in ['project','paper']:
            # Cash, stock-day eligibility and valuation coverage are identical for the H10 equal book.
            d,t,err=run_book(m,fn,grid,(st,en,en),10,FEE[fee])
            baseline[(scope,fee)]=d
            dest=RESULT/'books/equal_H10'/fee
            dest.mkdir(exist_ok=True,parents=True)
            d.to_parquet(dest/f'{scope}.parquet')
            for arm in ['H10_T30','H5score_H10_T30']+(['R0','Rbuf','Rbridge'] if fee=='project' else []):
                frame=pd.read_parquet(RESULT/f'books/{arm}/{fee}/{scope}.parquet')
                s=period(frame,frame.index[0],frame.index[-1],d,None,idx,pd.Timestamp(en),m.days)
                for k in ['equal_end','equal_net','net_equal_window','excess_equal']:
                    results.loc[(results.arm==arm)&(results.scope==scope)&(results.fee==fee),k]=str(s[k].date()) if k=='equal_end' and pd.notna(s[k]) else s[k]
    results['stock_exposure']=1-results.cash_fraction
    results.to_csv(RESULT/'periods.csv',index=False)
    parts=[]
    for mode in ['industry','industry_annual']:
        dest=RESULT/mode
        ind=pd.read_parquet(dest/'daily.parquet')
        broad=total_return_indices()['800']
        cov=pd.read_csv(dest/'coverage.csv',dtype={'stage':str})
        for (stage,cal,arm,seed),g in ind.groupby(['stage','calendar','arm','seed']):
            g=g.set_index('date')
            final=g.index[-1]
            # Stage one and the first 2023 fragment are strict intermediate closes.
            settled=(str(stage) not in {'1','2023a'})
            end=g.index[-2] if settled and final==pd.Timestamp(cov[(cov.stage==str(stage))&(cov.calendar==cal)&(cov.arm==arm)&(cov.seed==seed)].scheduled.iloc[0]) else final
            benchmark_return=broad.at[end]/broad.at[g.index[0]]-1
            parts.append(dict(mode=mode,scope=str(stage),calendar=cal,arm=arm,seed=seed,first=g.index[0],last=final,last_close=end,net=g.nav.iloc[-1]-1,
                benchmark=benchmark_return,excess_close=g.nav.at[end]/g.nav.iloc[0]-1-benchmark_return,mdd=(g.nav/g.nav.cummax().clip(lower=1)-1).min(),fees=g.fee.sum(),
                turnover=(g.buy+g.sell).sum(),mean_names=g.positions.mean(),stock_exposure=(1-g.cash/g.nav).mean()))
    pd.DataFrame(parts).to_parquet(RESULT/'industry_metrics.parquet',index=False)
    bounds=[]
    for (h,k) in [(5,10),(10,30)]:
        s=pd.read_parquet(RESULT/f'scores_h{h}.parquet').groupby('signal_date').size()
        cutoff=np.minimum(s,np.maximum(k,np.ceil(.15*s))).astype(int)
        bounds.append(pd.DataFrame({'eligible':s,'k':k,'bound':cutoff,'bound_over_k':cutoff/k}).reset_index().assign(horizon=h))
    pd.concat(bounds).to_csv(RESULT/'b10_bound.csv',index=False)
    group=[]
    for scope,st,en in windows(m):
        for arm,hh in [('H5_T10',5),('H10_T30',10)]:
            books=[pd.read_parquet(RESULT/f'books/{n}/project/{scope}.parquet') for n in ['Rbuf',arm]]
            assert books[0].index.equals(books[1].index)
            combined=.7*books[0]+.3*books[1]
            eq0=baseline[(scope,'project')]
            eq1=eq0 if hh==10 else pd.read_parquet(E45/f'outputs/books/equal/project/{scope}.parquet')
            eq=.7*eq0+.3*eq1
            eq=eq.dropna(subset=['nav'])
            row=period(combined,combined.index[0],combined.index[-1],eq,None,idx,pd.Timestamp(en),m.days)
            a=m.days.get_loc(combined.index[0])
            holdings=np.zeros((len(combined),m.n))
            for n,units,w in [('Rbuf','new_units',.7),(arm,'units',.3)]:
                t=pd.read_parquet(RESULT/f'books/{n}/project/{scope}_orders.parquet')
                np.add.at(holdings,(t.day.to_numpy(int)-a,t.stock.to_numpy(int)),w*(t[units]-t.old_units))
            row.update(mean_stocks=(np.abs(holdings.cumsum(axis=0))>1e-13).sum(axis=1).mean(),stock_exposure=1-row['cash_fraction'])
            group.append(dict(scope=scope,arm=arm,**row))
    pd.DataFrame(group).to_csv(RESULT/'mix_periods.csv',index=False)
    n=len(m.days)
    first=[]
    for sg in ['seg1','seg2']:
        r=pd.read_parquet(RESULT/f'books/Rbuf/project/{sg}_orders.parquet')
        b=pd.read_parquet(RESULT/f'books/Rbridge/project/{sg}_orders.parquet')
        cols=['day','phase','stock']
        r=r.groupby(cols)[['target','flow','fee']].sum()
        b=b.groupby(cols)[['target','flow','fee']].sum()
        r,b=r.align(b,fill_value=0)
        d=(r-b).abs().max(axis=1)
        hit=d[d>1e-12].index[0]
        first.append(dict(stage=sg,date=m.days[hit[0]],sleeve=hit[1],symbol=m.symbols[hit[2]],legacy_target=r.at[hit,'target'],exact_target=b.at[hit,'target'],
                          legacy_flow=r.at[hit,'flow'],exact_flow=b.at[hit,'flow']))
    pd.DataFrame(first).to_csv(RESULT/'first_bridge_difference.csv',index=False)


if __name__=='__main__':run()

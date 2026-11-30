"""Settle author decisions on consecutive observed signal days and preserve the matched controls."""
import argparse
import hashlib
import numpy as np
import pandas as pd
from account44 import OUT, FEE, SEG300, SEG800, kernel, market, run_book, target_grid
from account_summary44 import period, total_return_indices
from core42 import monthly
from score_audit44 import by_day

ARMS=['author','author_static_n','author_random_n']

def windows(m,pool,entries):
    native=SEG300 if pool=='300' else SEG800
    yeardays=m.days[m.days.year==2025]
    spans=[(f'history_{i}',s) for i,s in enumerate(native,1)]+[('paper2025',(yeardays[0],yeardays[-1],yeardays[-1]))]
    for scope,span in spans:
        start,end,stop=m.days.get_indexer(pd.to_datetime(span))
        local=entries[(entries>=start)&(entries<=stop)]
        if not len(local):
            continue
        for run,group in enumerate(np.split(local,np.where(np.diff(local)!=1)[0]+1),1):
            # The scheduled end permits exactly five trading days of holding; an
            # incompletely observed span may settle up to five opens after its last score.
            last=min(int(group[-1])+5,end)
            actual_stop=min(stop,last)
            if group[0]>actual_stop:
                continue
            actual=(m.days[group[0]],m.days[last],m.days[actual_stop])
            expected_days=max(0,min(end-5,stop)-start+1)
            covered=((group+5<=end)&(group<=stop)).sum()
            yield scope,run,group,actual,expected_days,covered

def execute(pool):
    source=OUT/f'signals/author/h5/{pool}.parquet'
    with source.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
        f.seek(0)
        data=pd.read_parquet(f)
    if data.empty:
        raise ValueError('No actual author results')
    m=market(pool!='300')
    fn=kernel()
    ix=total_return_indices().get(pool)
    assert not data.duplicated(['signal_date','instrument']).any()
    assert np.array_equal(data.signal_date.to_numpy(dtype='datetime64[ns]'),m.days.to_numpy()[data.entry_idx-1])
    assert (data.groupby('entry_idx').active_n.nunique()==1).all()
    entries=np.array(sorted(data.entry_idx.unique()),dtype=int)
    dest=OUT/f'author_accounts/{pool}/{digest[:16]}'
    dest.mkdir(exist_ok=True,parents=True)
    active=data[data.active_n.gt(0)]
    diagnostics=by_day(active,ARMS) if len(active) else pd.DataFrame()
    if len(diagnostics):
        diagnostics.to_parquet(dest/'rank_daily.parquet',index=False)
    all_metrics=[]; all_months=[]; all_annual=[]; rank_rows=[]
    for scope,segment,group,span,expected_days,covered in windows(m,pool,entries):
        frame=data[data.entry_idx.isin(group)]
        valid=frame[frame.active_n.gt(0)]
        if len(diagnostics):
            tradable=group[(group+5<=m.days.get_loc(span[2]))]
            block=diagnostics[diagnostics.entry_idx.isin(tradable)]
            for arm,g in block.groupby('arm'):
                n=g.d10_labelled.sum()
                rank_rows.append(dict(scope=scope,segment=segment,arm=arm,decision_days=len(group),
                                      scored_mature_days=len(g),rankic_days=g.rank_ic.count(),rankic=g.rank_ic.mean(),
                                      d10_selected=g.d10_selected.sum(),d10_labelled=n,
                                      bottom_half=g[[f'd{k}_count' for k in range(1,6)]].sum().sum()/n if n else np.nan))
        zero_by_arm={}
        for scheme in ['zero','paper','project','double']:
            equal=None
            for arm in ['equal']+ARMS:
                if arm=='equal':
                    grid=target_grid(m,frame,'equal','Pool')
                elif len(valid):
                    grid=target_grid(m,valid,arm,'Top10')
                else:
                    grid=(np.full((len(m.days),1),-1,np.int32),np.zeros(len(m.days),np.int32))
                d,t,err=run_book(m,fn,grid,span,5,FEE[scheme])
                path=dest/f'{scope}/{segment}/{arm}/{scheme}'
                path.mkdir(exist_ok=True,parents=True)
                d.to_parquet(path/'daily.parquet')
                t.to_parquet(path/'transactions.parquet',compression='zstd',index=False)
                if arm=='equal':
                    equal=d
                if scheme=='zero':
                    zero_by_arm[arm]=d
                tag=dict(scope=scope,segment=segment,pool=pool,arm=arm,fee_scheme=scheme)
                metrics=period(d,d.index[0],d.index[-1],equal,zero_by_arm[arm],ix,span[1],m.days)
                all_metrics.append(dict(**tag,observed_signals=len(group),registered_entry_days=expected_days,
                                        covered_entry_days=covered,covered_first_signal=m.days[group[0]-1],
                                        covered_last_signal=m.days[group[-1]-1],cash_signals=frame.groupby('entry_idx').active_n.first().eq(0).sum(),
                                        ledger_error=err,source_sha256=digest,exceeds25=metrics['cagr']>.25,**metrics,**d.attrs))
                all_months.append(monthly(d,m.days).reset_index().assign(**tag))
                for year,part in d.groupby(d.index.year):
                    all_annual.append(dict(**tag,year=year,
                                           **period(d,part.index[0],part.index[-1],equal,zero_by_arm[arm],ix,span[1],m.days)))
    result=pd.DataFrame(all_metrics)
    result.to_csv(dest/'summary.csv',index=False)
    pd.DataFrame(rank_rows).to_csv(dest/'rank_summary.csv',index=False)
    nonempty=[f for f in all_months if len(f)]
    (pd.concat(nonempty,ignore_index=True) if nonempty else all_months[0]).to_csv(dest/'monthly.csv',index=False)
    pd.DataFrame(all_annual).to_csv(dest/'annual.csv',index=False)
    assert result.ledger_error.max()<1e-8
    print(pool,str(dest),len(result),'segment-accounts')
    return dest
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('pool',choices=['300','800','800ex300'])
    execute(parser.parse_args().pool)

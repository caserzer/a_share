"""Summarize independent account segments and align net, zero-fee, equal and index windows."""
import argparse
import json
from functools import lru_cache
import numpy as np
import pandas as pd
from account44 import OUT, SUMMARY, SEG300, SEG800
from core42 import monthly, original

def total_return_indices():
    raw=json.loads((original.PRIVATE/'net_excess_20261116/H00300.CSI.json').read_text())['data']
    frames = {'300':pd.DataFrame(raw['items'],columns=raw['fields']),
              '800':pd.read_parquet(original.STORE/'index800.parquet')}
    return {k:f.set_index(pd.to_datetime(f.trade_date)).close.sort_index() for k,f in frames.items()}

@lru_cache(maxsize=100)
def read_daily(path):
    return pd.read_parquet(path,columns=['nav','fee','gross_pnl','buy','sell','crossed','blocked_budget','cash','planned','positions'])

def ret(frame, start, end):
    if end is None or start>end or start not in frame.index or end not in frame.index:
        return np.nan
    pos=frame.index.get_loc(start)
    return frame.nav.at[end] / (frame.nav.iloc[pos-1] if pos else 1.) - 1

def period(frame,start,end,eq,zero,idx,settlement_date,calendar):
    # Beginning of a year is measured from the previous available account mark.
    sub=frame.loc[start:end]
    pos=frame.index.get_loc(start)
    initial=frame.nav.iloc[pos-1] if pos else 1.
    net=ret(frame,start,end)
    drawdown=(sub.nav/sub.nav.cummax().clip(lower=initial)-1).min()
    # When the cash book resets at an open, the index has no corresponding opening
    # mark in the archived total-return file. Compare close-to-close on common dates.
    eq_end=min(end,eq.index[-1]) if eq is not None else None
    equal_net=ret(eq,start,eq_end) if eq is not None else np.nan
    zero_end=min(end,zero.index[-1]) if zero is not None and len(zero) else None
    zero_net=ret(zero,start,zero_end) if zero_end is not None else np.nan
    last_close=calendar[calendar.get_loc(end)-1] if end==settlement_date else end
    first_close=frame.index[pos-1] if pos else start
    index_ok=idx is not None and first_close in idx.index and last_close in idx.index and first_close<=last_close
    index_net=idx.at[last_close]/idx.at[first_close]-1 if index_ok else np.nan
    net_idx=frame.nav.at[last_close]/frame.nav.at[first_close]-1 if index_ok else np.nan
    net_eq=ret(frame,start,eq_end)
    duration = (end-start).days if not pos else (end - frame.index[pos-1]).days
    return dict(start=start,end=end,days=len(sub),net=net,cagr=np.expm1(np.log1p(net)*365.2425/duration) if duration else np.nan,
                max_drawdown=drawdown,turnover=(sub.buy+sub.sell).sum()/initial,fees=sub.fee.sum()/initial,
                fee_absolute=sub.fee.sum(),blocked_budget=sub.blocked_budget.sum()/initial,
                planned=sub.planned.sum()/initial,cash_fraction=(sub.cash/sub.nav).mean(),
                equal_end=eq_end,equal_net=equal_net,net_equal_window=net_eq,excess_equal=net_eq-equal_net,
                index_start=first_close if index_ok else pd.NaT,index_end=last_close if index_ok else pd.NaT,
                index_net=index_net,net_index_window=net_idx,excess_index=net_idx-index_net,
                zero_end=zero_end,zero_net=zero_net,net_zero_window=ret(frame,start,zero_end),
                cost_drag=zero_net-ret(frame,start,zero_end))

def main():
    indices=total_return_indices()
    root=OUT/'accounts'
    months=[]; years=[]; spans=[]
    for done in sorted(root.glob('*/*/*/*/*/*/*/complete.csv')):
        path=done.parent
        family,pool,signal_h,hold,seats,arm,scheme=path.relative_to(root).parts
        tag=dict(family=family,pool=pool,signal_h=int(signal_h[1:]),hold=int(hold[1:]),seats=seats,arm=arm,fee_scheme=scheme)
        dates=pd.read_csv(SUMMARY/f'calendar_{pool}.csv',parse_dates=['date'])
        calendar=pd.DatetimeIndex(dates.date)
        refs=SEG300 if pool=='300' else SEG800
        for row in pd.read_csv(done).itertuples(index=False):
            seg=row.segment
            tag['segment']=seg
            filename=f'daily_{seg}.parquet'
            f=read_daily(path/filename)
            equal_path=path.parents[2]/'Pool'/'equal'/scheme/filename
            eq=read_daily(equal_path) if equal_path.exists() else None
            zero_path=path.parent/'zero'/filename
            z=read_daily(zero_path) if zero_path.exists() else None
            settlement=pd.Timestamp(refs[seg-1][1]) if seg!=2025 else calendar[calendar.year==2025][-1]
            idx=indices.get(pool)
            args=[eq,z,idx,settlement,calendar]
            sg=period(f,f.index[0],f.index[-1],*args)
            spans.append({**tag,**sg,'exceeds25':sg['cagr']>.25,
                          'scheduled_stop':row.scheduled_stop,'first_missing_valuation':row.first_missing_valuation,
                          'missing_instrument':row.missing_instrument,'missing_mark':row.missing_mark,
                          'ledger_error':row.ledger_error,'trade_rows':row.trades})
            for year,g in f.groupby(f.index.year):
                years.append({**tag,'year':year,**period(f,g.index[0],g.index[-1],*args)})
            m=monthly(f,calendar).reset_index()
            m['settlement_open_end'] = m.month.eq(str(settlement.to_period('M'))) & (settlement==f.index[-1])
            for field,val in tag.items(): m[field]=val
            months.append(m)
    assert months
    pd.concat(months,ignore_index=True).to_csv(SUMMARY/'monthly.csv',index=False)
    pd.DataFrame(years).to_csv(SUMMARY/'annual.csv',index=False)
    pd.DataFrame(spans).to_csv(SUMMARY/'segments.csv',index=False)
if __name__=='__main__':
    main()

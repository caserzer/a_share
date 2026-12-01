from paths47 import *
import sys
sys.path[:0]=[str(E46/'code'),str(PRIVATE/'vendor')]
from statistics46 import contrasts
from core42 import monthly
from itertools import combinations
def index_close():
    body=json.loads((PRIVATE/'net_excess_20261116/H00300.CSI.json').read_text())['data']
    raw=pd.DataFrame(body['items'],columns=body['fields'])
    return raw.set_index(pd.to_datetime(raw.trade_date)).close.sort_index()
def run():
    idx=index_close();summary=[];months=[];annual=[];coverage=[];pnl=[];benchmark=[]
    n1=ep(41)/'sources/n1/five_minute_daily.parquet'
    partial=pd.read_parquet(n1,columns=['date','instrument']).drop_duplicates()
    partial['date']=pd.to_datetime(partial.date)
    for f in sorted((OUT/'books').glob('*/*/*/*/status.json')):
        info=json.loads(f.read_text());z=f.parent
        df=pd.read_parquet(z/'daily.parquet');df.index=pd.to_datetime(df.pop('date'))
        t=pd.read_parquet(z/'orders.parquet')
        act=pd.read_parquet(z/'actions.parquet');tag={k:info[k] for k in ['pool','arm','capital','seg']};capital=tag['capital']
        if df.empty:
            summary.append(info);continue
        e=t.assign(external_cny=t.external_shares*t.open).groupby(['date','instrument']).agg(external_cny=('external_cny','sum'),open=('open','first'))
        ee=e[e.external_cny.abs()>1e-6].reset_index();ee['date']=pd.to_datetime(ee.date)
        covered=ee.merge(partial,on=['date','instrument'],validate='1:1')
        coverage.append(dict(**tag,orders=len(ee),filled_cny=ee.external_cny.abs().sum(),aggregate_only_matched_orders=len(covered),aggregate_only_matched_cny=covered.external_cny.abs().sum()))
        fees=t.groupby('date').fee.sum()
        net=e.external_cny.groupby(level=0).sum()
        paid=act[act.event=='cash_payment'].groupby('date').value_or_shares.sum()
        def series(x):
            x=x.copy();x.index=pd.to_datetime(x.index);return x.reindex(df.index,fill_value=0)
        c=capital+(series(paid)-series(net)-series(fees)).cumsum()
        err_cash=max(abs(c-df.cash));err_nav=max(abs(df.nav-df.cash-df.stock_value-df.receivable))
        assert err_cash<1e-4 and err_nav<1e-5
        np.testing.assert_allclose(t.fee.sum(),t[['commission','transfer','stamp']].sum().sum(),atol=1e-6,rtol=0)
        if (z/'holdings.parquet').exists():
            h=pd.read_parquet(z/'holdings.parquet');value=series(h.groupby('date').stock_value.sum())
            np.testing.assert_allclose(value,df.stock_value,atol=1e-6,rtol=0)
        strict=df.iloc[:-1].copy() if info['status']=='complete' else df.copy()
        strict['crossed']=0. # monthly helper expects the column; only registered net/fee/gross/turnover are retained.
        m=monthly(strict,DAYS).reset_index().drop(columns='crossed').assign(**tag)
        months.append(m)
        ret=strict.nav.pct_change();active=(ret-idx.reindex(strict.index).pct_change(fill_method=None)).dropna()
        fee=df.fee.sum();d_nav=df.nav.iloc[-1]-capital
        summary.append(dict(**info,complete_months=len(m),last_nav=df.nav.iloc[-1],net_return=df.nav.iloc[-1]/capital-1,fees_cny=fee,planned_cny=df.planned.sum(),filled_cny=df.filled.sum(),fill_ratio=df.filled.sum()/df.planned.sum(),blocked_cny=df.blocked.sum(),lot_residual_cny=df.lot_residual.sum(),mean_cash_fraction=(df.cash/df.nav).mean(),mean_holdings=df.positions.mean(),active_ir=active.mean()/active.std()*np.sqrt(252),cash_error=err_cash,nav_error=err_nav,turnover=((df.buy+df.sell)/df.nav.shift().fillna(capital)).sum()))
        pnl.append(dict(**tag,net_pnl=d_nav,gross_pnl=df.gross_pnl.sum(),fee=fee,cash_paid=paid.sum(),terminal_stock=df.stock_value.iloc[-1],terminal_receivable=df.receivable.iloc[-1],terminal_cash=df.cash.iloc[-1]))
        benchmark.append(pd.DataFrame({'date':strict.index,'nav':strict.nav,'index':idx.reindex(strict.index),'active_return':active}).assign(**tag))
        r=strict.nav.pct_change();r.iloc[0]=strict.nav.iloc[0]/capital-1
        for y,g in r.groupby(r.index.year):
            curve=np.r_[1,(1+g).cumprod()];br=idx.pct_change(fill_method=None).reindex(g.index)
            # First day's opening cash was established at the open; no same-clock first return for the close index.
            annual.append(dict(**tag,year=y,start=g.index.min(),end=g.index.max(),n=len(g),net=curve[-1]-1,drawdown=min(curve/np.maximum.accumulate(curve)-1),benchmark_close_to_close=idx.at[g.index[-1]]/idx.at[g.index[0]]-1,account_same_closes=strict.nav.at[g.index[-1]]/strict.nav.at[g.index[0]]-1))
    S=pd.DataFrame(summary);S.to_csv(OUT/'account_summary.csv',index=False)
    pd.DataFrame(annual).to_csv(OUT/'account_years.csv',index=False);pd.DataFrame(coverage).to_csv(OUT/'e2b_coverage.csv',index=False);pd.DataFrame(pnl).to_csv(OUT/'pnl_reconciliation.csv',index=False)
    write(pd.concat(benchmark,ignore_index=True),'benchmark_daily')
    months=pd.concat(months,ignore_index=True);months.to_csv(OUT/'account_months.csv',index=False)
    diffs=[];all_stats=[]
    for (pool,capital),g in months.groupby(['pool','capital']):
        pv=g.pivot(index=['seg','month'],columns='arm',values='net')
        comparisons=[('B','A'),('B_raw','A'),('B','B_raw'),('A_level','A'),('B','A_level')] if pool=='300' else [('transfer_B','transfer_A'),('B','A')]
        for a,b in comparisons:
            if not {a,b}.issubset(pv.columns):continue
            d=(pv[a]-pv[b]).rename('delta').dropna().reset_index().rename(columns={'seg':'stage'})
            if d.empty:continue
            name=f'{a}-{b}';q=S[(S.pool==pool)&(S.capital==capital)&S.arm.isin([a,b])]
            full=len(q)==2*len(SEG[pool]) and q.status.eq('complete').all()
            diffs.append(d.assign(pool=pool,capital=capital,comparison=name,full=full))
            if full:
                records=contrasts(name,d)
            else:
                records=[dict(comparison=name,stage=stage,n=len(v),bp=v.delta.mean()*1e4) for stage,v in [*d.groupby('stage'),('all',d)]]
            all_stats.extend(dict(**r,pool=pool,capital=capital,complete=full) for r in records)
    if diffs:pd.concat(diffs).to_csv(OUT/'paired_monthly.csv',index=False)
    pd.DataFrame(all_stats).to_csv(OUT/'paired_statistics.csv',index=False)
    ic_stats=[]
    for pool in SEG:
        ic=pd.read_parquet(OUT/f'daily_ic_{pool}.parquet').pivot(index='date',columns='arm',values='rankic')
        pairs=[('B','A'),('A_level','A'),('B','B_raw'),('B','A_level'),('B_raw','A')] if pool=='300' else [('B','A'),('transfer_B','transfer_A')]
        for a,b in pairs:
            dates=[]
            for seg,(st,en) in enumerate(SEG[pool],1):
                i,j=DAYS.get_indexer(pd.to_datetime([st,en]))
                # Only observations whose whole open-to-open label is contained in this segment.
                sub=(ic[a]-ic[b]).reindex(DAYS[i-1:j-10]).dropna()
                for month,z in sub.groupby(sub.index.to_period('M')):
                    if len(z)==sum(DAYS.to_period('M')==month):dates.append((seg,str(month),z.mean()))
            out=contrasts(a+'-'+b,pd.DataFrame(dates,columns=['stage','month','delta']))
            for r in out:
                for c in ['bp','lower','upper','drop3']:r[c]/=1e4
                r['mean_delta_rankic']=r.pop('bp')
                ic_stats.append(dict(**r,pool=pool))
    pd.DataFrame(ic_stats).to_csv(OUT/'ic_monthly_paired_statistics.csv',index=False)
if __name__=='__main__':run()

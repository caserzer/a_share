from paths47 import *
def run():
    parts=[];opps=[]
    for f in sorted((OUT/'books').glob('*/*/*/*/status.json')):
        z=f.parent;meta=json.loads(f.read_text());pool=meta['pool']
        tag={k:meta[k] for k in ['pool','arm','capital','seg']}
        s=pd.read_parquet(OUT/f'scores_{pool}.parquet',columns=['entry_idx','instrument','h10'])
        o=pd.read_parquet(z/'orders.parquet')
        if o.empty:continue
        orders=o.drop_duplicates(['date','instrument']).copy()
        orders['missed_cny']=(orders.planned_broker_shares-orders.executed_broker_shares)*orders.open
        orders=orders.merge(s.rename(columns={'entry_idx':'day'}),on=['day','instrument'],how='left',validate='m:1')
        end=DAYS.get_loc(pd.Timestamp(SEG[pool][meta['seg']-1][1]))
        orders.loc[orders.day+10>end,'h10']=np.nan
        active=orders[orders.missed_cny.abs()>1e-6].copy()
        active['reason']=np.where(~np.where(active.missed_cny>0,active.can_buy,active.can_sell),'directional','rounding_or_cash')
        active['opportunity_h10']=active.missed_cny*active.h10
        opps.append(active[['day','date','instrument','reason','missed_cny','h10','opportunity_h10']].assign(**tag))
        if not (z/'holdings.parquet').exists():continue
        d=pd.read_parquet(z/'daily.parquet').set_index('date')
        h=pd.read_parquet(z/'holdings.parquet').pivot(index='date',columns='instrument',values='stock_value').reindex(d.index).fillna(0)
        t=o.assign(flow=o.flow_shares*o.open).pivot_table(index='date',columns='instrument',values='flow',aggfunc='sum').reindex(index=h.index,columns=h.columns,fill_value=0).fillna(0)
        ac=pd.read_parquet(z/'actions.parquet')
        en=ac[ac.event.eq('cash_entitlement')].pivot_table(index='date',columns='instrument',values='value_or_shares',aggfunc='sum').reindex(index=h.index,columns=h.columns,fill_value=0).fillna(0)
        gross=h.diff().fillna(h)-t+en
        fee=o.pivot_table(index='date',columns='instrument',values='fee',aggfunc='sum').reindex(index=h.index,columns=h.columns,fill_value=0).fillna(0)
        pnl=gross-fee
        returns=d.nav.diff().fillna(d.nav-meta['capital'])
        np.testing.assert_allclose(pnl.sum(axis=1),returns,rtol=0,atol=1e-5)
        for name,arr in [('gross',gross),('fee',fee),('net',pnl)]:
            a=arr.stack();a=a[a.abs()>1e-10].rename(name)
            if name=='gross':series=[a]
            else:series.append(a)
        parts.append(pd.concat(series,axis=1).fillna(0).reset_index().assign(arm=meta['arm'],segment=meta['seg']))
    if parts:write(pd.concat(parts),'l1_stock_daily_pnl')
    if opps:write(pd.concat(opps),'unfilled_h10_opportunity')
if __name__=='__main__':run()

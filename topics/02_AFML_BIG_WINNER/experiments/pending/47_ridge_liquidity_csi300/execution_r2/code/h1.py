from paths47 import *
def strat(series,invert=False):
    r=series.where(series.gt(0)) if invert else series
    if invert:r=1/r
    p=r.groupby(level=0).rank(pct=True)
    return pd.cut(p,[-np.inf,1/3,2/3,np.inf],labels=['low','middle','high']).astype('string').fillna('missing').to_numpy()
def run():
    s=pd.read_parquet(E46/'results/scores_h5.parquet')
    raw=pd.read_parquet(OUT/'f0_300_daily.parquet',columns=KEY+['amihud20_raw','adv20_raw'])
    n=len(s);s=s.merge(raw,on=KEY,validate='1:1').sort_values(['entry_idx','score','instrument'],ascending=[True,False,False])
    assert len(s)==n
    s['rank']=s.groupby('entry_idx').cumcount()+1
    s['band']=np.select([s['rank']<=10,s['rank']<=30],['1-10','11-30'],default='outside')
    for name,field in [('impact','amihud20_raw'),('inverse_adv','adv20_raw')]:
        s[name]=strat(s.set_index('entry_idx')[field],name=='inverse_adv')
    op=pd.read_parquet(PRIVATE/'qfq_open.parquet').where(pd.read_parquet(PRIVATE/'opening_trade_status_v2.parquet').eq(1))
    body=json.loads((PRIVATE/'net_excess_20261116/H00300.CSI.json').read_text())['data']
    index=pd.DataFrame(body['items'],columns=body['fields']).set_index('trade_date').open
    index.index=pd.to_datetime(index.index);idx=index.reindex(DAYS).to_numpy()
    daily=[];traces=[]; stock=[]
    for seg,(st,en) in enumerate(SEG['300'],1):
        a,b=DAYS.get_indexer(pd.to_datetime([st,en]))
        g=s[s.entry_idx.between(a,b)].copy()
        e=g.entry_idx.to_numpy();j=op.columns.get_indexer(g.instrument);assert j.min()>=0
        eligible=e+10<=b
        prices=[op.to_numpy()[np.minimum(e+k,len(op)-1),j] for k in [0,5,10]]
        paired=eligible&np.isfinite(np.prod(prices,axis=0))
        bench=eligible.copy()
        for k in [0,5,10]:bench &= np.isfinite(idx[np.minimum(e+k,len(idx)-1)])
        g['endpoint_status']=np.select([~eligible,~paired,~bench],['segment_boundary','stock_open_missing_or_suspended','index_open_missing'],default='paired_index')
        for k,h in [(0,5),(5,10)]:
            ret=np.where(paired,prices[h//5]/prices[k//5]-1,np.nan)
            index_ret=np.where(bench,idx[np.minimum(e+h,len(idx)-1)]/idx[np.minimum(e+k,len(idx)-1)]-1,np.nan)
            g[f'gross_{k}']=ret
            g[f'index_excess_{k}']=ret-index_ret
            g[f'pool_excess_{k}']=ret-pd.Series(ret,index=g.index).groupby(g.entry_idx).transform('mean')
        g['segment']=seg
        cohort=g[g.band!='outside'].copy()
        stock.append(cohort)
        for arm in ['H5_T10','H5_T30']:
            root=E46/'results/books'/arm/'project'
            t=pd.read_parquet(root/f'seg{seg}_orders.parquet')
            d=pd.read_parquet(root/f'seg{seg}.parquet')
            np.testing.assert_allclose(t.groupby('day').fee.sum().reindex(range(a,b+1),fill_value=0),d.fee,rtol=0,atol=1e-10)
            opr=t.groupby('day').external.sum().reindex(range(a,b+1),fill_value=0)
            np.testing.assert_allclose(1-(opr+d.fee.to_numpy()).cumsum(),d.cash,rtol=0,atol=1e-8)
            t['instrument']=op.columns[t.stock.astype(int)]
            t=t.merge(g.rename(columns={'entry_idx':'day'})[['day','signal_date','instrument','rank','band','impact','inverse_adv','gross_0','gross_5']],on=['day','instrument'],how='left',validate='m:1')
            for col in ['band','impact','inverse_adv']:t[col]=t[col].fillna('outside_pool')
            t['kind']=np.select([t.target.le(0),t.old_units.gt(0)],['exit_or_overdue','incumbent'],default='new')
            t['no_external_order']=t.external.eq(0)
            t['planned_flow']=t.flow+t.blocked
            key=[t.day,t.stock]
            v=t.planned_flow
            buys=v.clip(lower=0).groupby(key).transform('sum');sells=(-v.clip(upper=0)).groupby(key).transform('sum')
            t['planned_external']=v*np.nan_to_num(np.where(v>0,(buys-sells).clip(lower=0)/buys.where(buys>0),(sells-buys).clip(lower=0)/sells.where(sells>0)))
            t['filled_value']=t.external.abs();t['planned_value']=t.planned_external.abs()
            t['blocked_cash']=t.blocked
            t['opportunity_first5']=t.blocked*t.gross_0
            t['actual_position_value']=t.units*op.to_numpy()[t.day,t.stock]
            t['actual_first5_pnl']=t.actual_position_value*t.gross_0
            t['actual_second5_same_cohort_pnl']=t.actual_position_value*(1+t.gross_0)*t.gross_5
            traces.append(t.assign(book=arm,segment=seg))
    cohort=pd.concat(stock);write(cohort,'h1_cohorts');t=pd.concat(traces);write(t,'h1_order_trace')
    for stratifier in ['impact','inverse_adv']:
        by=['segment','signal_date','band',stratifier]
        metrics=[k for k in cohort if k.startswith(('gross_','index_excess_','pool_excess_'))]
        cells=cohort.groupby(by)[metrics].mean().join(cohort.groupby(by)[metrics].count().add_suffix('_n'))
        daily.append(cells.reset_index().rename(columns={stratifier:'stratum'}).assign(scheme=stratifier))
    daily=pd.concat(daily);write(daily,'h1_date_cells')
    daily.groupby(['scheme','band','stratum'])[metrics].agg(['mean','count']).to_csv(OUT/'h1_summary.csv')
    agg=[]
    for col in ['impact','inverse_adv']:
        group=t.groupby(['book','band',col,'kind'])
        v=group[['planned_value','filled_value','fee','blocked_cash','opportunity_first5','no_external_order','actual_first5_pnl','actual_second5_same_cohort_pnl']].sum(min_count=1)
        v['rows']=group.size();v['fill_ratio']=v.filled_value/v.planned_value
        agg.append(v.reset_index().rename(columns={col:'stratum'}).assign(scheme=col))
    pd.concat(agg).to_csv(OUT/'h1_orders.csv',index=False)
if __name__=='__main__':run()

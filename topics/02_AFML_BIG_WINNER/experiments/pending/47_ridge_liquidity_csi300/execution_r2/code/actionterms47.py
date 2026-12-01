"""Deduplicate implementation records using dated entitlement terms, checking competing economic amounts."""
from paths47 import *
import gzip,re
from functools import lru_cache
@lru_cache(maxsize=1)
def retail_rates():
    source=Path.home()/'.cache/a_share/ep30_d2/backfill_v2/normalized/corporate_actions.parquet'
    data=pd.read_parquet(source)
    values={}
    for r in data[data.IMPL_PLAN_PROFILE.str.contains('中小股东',na=False)&(data.notice_date<data.ex_date)].itertuples():
        match=re.search(r'中小股东10派([0-9.]+)元',r.IMPL_PLAN_PROFILE)
        if match:values[r.instrument,r.ex_date]=float(match.group(1))/10
    return values
@lru_cache(maxsize=1)
def opening_references():
    daily=pd.read_parquet(RUN/'sources/ep46_followup_v2/sources/daily.parquet',columns=['date','instrument','pre_close'])
    official=daily.set_index(['date','instrument']).pre_close
    limits=pd.read_parquet(WIDE/'limits/daily.parquet')
    limits['date']=pd.to_datetime(limits.trade_date)
    limits['instrument']=limits.ts_code.str[-2:]+limits.ts_code.str[:6]
    limits=limits.set_index(['date','instrument'])
    mid=(limits.up_limit+limits.down_limit)/2
    return official.combine_first(mid)
def terms(code,close,adj):
    f=RUN/'sources/dividend'/(code+'.json.gz')
    body=json.loads(gzip.decompress(f.read_bytes()))['data']
    table=pd.DataFrame(body['items'],columns=body['fields'])
    ex=table[table.div_proc.eq('实施') & table.ex_date.notna()].copy()
    ex['date']=pd.to_datetime(ex.ex_date)
    ex['cash_div_tax']=ex.cash_div_tax.fillna(0.)
    ex['stk_div']=ex.stk_div.fillna(ex[['stk_bo_rate','stk_co_rate']].sum(axis=1,min_count=1)).fillna(0.)
    economics=['record_date','pay_date','div_listdate','cash_div_tax','stk_div']
    good=[];unknown=[]
    for date,g in ex[ex.date.isin(close.index)].groupby('date'):
        known=g.imp_ann_date.notna() & (pd.to_datetime(g.imp_ann_date)<date)
        if not known.all():
            # Later identical records add no information to a previously announced entitlement.
            covered=g[known][economics].drop_duplicates()
            if len(g[economics].drop_duplicates().merge(covered,on=economics))!=len(g[economics].drop_duplicates()):
                unknown.append(date);continue
        u=g[known].sort_values('imp_ann_date').drop_duplicates(economics)
        if len(u)>1 and (code,date) in retail_rates():
            matches=u[np.isclose(u.cash_div_tax,retail_rates()[code,date],rtol=0,atol=1e-8)]
            if len(matches)==1:u=matches
        if len(u)>1:
            i=close.index.get_loc(date)
            ref=np.nan
            if i:
                old=close.iloc[i-1]
                if np.isfinite(old):ref=opening_references().get((date,code),np.nan)
            candidates=[u]+[u.iloc[[k]] for k in range(len(u))]
            ranked=sorted(((abs((old-h.cash_div_tax.sum())/(1+h.stk_div.sum())-ref),k) for k,h in enumerate(candidates))) if np.isfinite(ref) else []
            if not ranked or ranked[0][0]>.011 or (len(ranked)>1 and ranked[1][0]-ranked[0][0]<1e-7):
                unknown.append(date);continue
            u=candidates[ranked[0][1]]
        good.extend(u.itertuples(index=False))
    return good,unknown

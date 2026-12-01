"""Price the registered matched orders on observed bar windows, preserving the clock and side."""
from paths47 import *
from broker47 import charges
def run():
    base=RUN/'sources/ep46_followup_v2/E2b'
    raw=pd.read_parquet(base/'raw5.parquet')
    receipts=pd.read_csv(base/'raw5_receipts.csv')
    for r in receipts.itertuples():
        z=raw[(raw.instrument==r.symbol)&raw.date.between(r.start,r.end)].drop(columns='instrument')
        assert len(z)==r.rows and hashlib.sha256(z.to_csv(index=False).encode()).hexdigest()==r.csv_sha256
    assert not raw.duplicated(['time','instrument']).any()
    assert (raw.time.str[:8]==raw.date.str.replace('-','')).all()
    raw['end']=raw.time.str[8:12];assert raw.end.min()=='0935'
    for k in ['open','high','low','close','amount','volume']:raw[k]=pd.to_numeric(raw[k])
    limits=pd.read_parquet(WIDE/'limits/daily.parquet')
    limits['instrument']=limits.ts_code.str[-2:]+limits.ts_code.str[:6];limits['date']=pd.to_datetime(limits.trade_date).dt.strftime('%Y-%m-%d')
    raw=raw.merge(limits[['date','instrument','up_limit','down_limit']],how='left',on=['date','instrument'],validate='m:1')
    raw['bar_vwap']=raw.amount/raw.volume.where(raw.volume>0)
    raw['valid']=raw.volume.ge(0)&raw.amount.ge(0)&(raw.volume.eq(0)&raw.amount.eq(0)|raw.bar_vwap.between(raw.low-.011,raw.high+.011))&raw.up_limit.gt(raw.down_limit)
    bars={}
    for (date,sym),g in raw[raw.end.isin(['0935','0940','0945'])].groupby(['date','instrument']):
        for window,ends in [(5,['0935']),(15,['0935','0940','0945'])]:
            v=g[g.end.isin(ends)]
            if sorted(v.end)!=ends or not v.valid.all():continue
            for buy in [True,False]:
                legal=v[(v.low<v.up_limit-1e-6) if buy else (v.high>v.down_limit+1e-6)]
                vol=legal.volume.sum();amount=legal.amount.sum()
                bars[date,sym,window,buy]=(vol,amount/vol if vol else np.nan,legal.bar_vwap.mean(),len(legal),len(v))
    master=pd.read_parquet(RUN/'sources/ep46_followup_v2/sources/stock_basic.parquet').set_index('instrument')
    checks=[];data=[]
    for f in sorted((OUT/'books').glob('*/*/*/*/status.json')):
        z=json.loads(f.read_text());tag={k:z[k] for k in ['pool','arm','capital','seg']}
        o=pd.read_parquet(f.parent/'orders.parquet').groupby(['date','instrument']).agg(q=('external_shares','sum'),price=('open','first'),plan=('planned_broker_shares','first')).reset_index()
        o=o[o.q.ne(0)];rows=[]
        for r in o[o.instrument.isin(raw.instrument.unique())].itertuples():
            buy=r.q>0
            for window in [5,15]:
                vals=bars.get((r.date,r.instrument,window,buy))
                if vals is None:continue
                vol,vwap,twap,eligible,total=vals
                wanted=int(abs(r.q));maxqty=int(np.floor(.10*vol))
                if maxqty>=wanted:fill=wanted
                elif master.at[r.instrument,'market']=='科创板':fill=maxqty if maxqty>=200 else 0
                else:fill=maxqty//100*100
                sign=1 if buy else -1
                open_value=fill*r.price
                fees=sum(charges(fill*vwap,r.date,buy))-sum(charges(open_value,r.date,buy)) if fill else 0.
                shortfall=sign*fill*(vwap-r.price) if fill else 0.
                rows.append(dict(**tag,date=r.date,instrument=r.instrument,window=window,side='buy' if buy else 'sell',order_shares=wanted,filled_shares=fill,unfilled_shares=wanted-fill,volume_shares=vol,eligible_bars=eligible,required_bars=total,open=r.price,vwap=vwap,twap_proxy=twap,order_open_cny=wanted*r.price,matched_open_cny=open_value,price_shortfall_cny=shortfall,fee_difference_cny=fees,cost_delta_cny=shortfall+fees))
        data.extend(rows)
        for window in [5,15]:
            u=pd.DataFrame([r for r in rows if r['window']==window])
            checks.append(dict(**tag,window=window,total_orders=len(o),total_external_cny=(o.q.abs()*o.price).sum(),covered_orders=len(u),covered_dates=u.date.nunique() if len(u) else 0,covered_cny=u.order_open_cny.sum() if len(u) else 0,filled_cny=u.matched_open_cny.sum() if len(u) else 0,unfilled_cny=(u.order_open_cny-u.matched_open_cny).sum() if len(u) else 0,cost_delta_cny=u.cost_delta_cny.sum() if len(u) else np.nan,cost_delta_bp=10000*u.cost_delta_cny.sum()/u.matched_open_cny.sum() if len(u) and u.matched_open_cny.sum() else np.nan))
    write(pd.DataFrame(data),'e2b_matched_orders')
    pd.DataFrame(checks).to_csv(OUT/'e2b_raw_windows.csv',index=False)
if __name__=='__main__':run()

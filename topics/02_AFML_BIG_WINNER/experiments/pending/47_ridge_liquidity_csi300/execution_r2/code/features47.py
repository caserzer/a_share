"""Build signal-close features. Missing action terms remove only that return observation."""
from paths47 import *
from actionterms47 import terms
D2 = Path.home()/'.cache/a_share/ep30_d2/backfill_v2/normalized'
NINE = [c for c in COLS if c.startswith(('volume_rel','turnover_rel','money_rel'))]
def caps(close, volume, turnover, pool):
    files=sorted((PRIVATE/'style_caps_20261117').glob('[0-9]'*8+'.json'))
    snapshots={}
    audit=[]
    for f in files:
        assert digest(f)==json.loads(f.with_suffix('.receipt.json').read_text())['sha256']
        body=json.loads(f.read_text())['data']
        s=pd.DataFrame(body['items'],columns=body['fields'])
        s.index=s.ts_code.str[-2:]+s.ts_code.str[:6]
        s=s.reindex(close.columns)
        dt=pd.Timestamp(f.stem)
        free=s.free_share.where(s.free_share.gt(0)&s.free_share.le(s.float_share*1.0001)&s.float_share.le(s.total_share*1.0001))
        snapshots[dt]=free
        if dt in close.index:
            implied=volume.loc[dt].div(turnover.loc[dt].where(turnover.loc[dt]>0))/10000
            for basis, field in [('free',free),('float',s.float_share)]:
                err=(implied/field-1).abs().replace([np.inf,-np.inf],np.nan).dropna()
                audit.append((dt,basis,len(err),err.median(),(err<.01).sum()))
    pd.DataFrame(audit,columns=['date','basis','n','median_absolute_relative_error','within_1pct']).to_csv(OUT/f'denominator_{pool}.csv',index=False)
    snaps=pd.DataFrame(snapshots).T
    return lagged_cap(close,snaps)
def lagged_cap(close,snaps):
    j=snaps.index.searchsorted(close.index,side='left')-1
    d=close.index.get_indexer(snaps.index)
    cap=snaps.iloc[np.maximum(0,j)].set_axis(close.index)*close*10000
    cap.iloc[(j<0)|((np.arange(len(j))-d[j.clip(0)])>7)]=np.nan
    return cap
def raw_features(base,pool):
    def read(k): return pd.read_parquet(base/(k+'.parquet'))
    close,adj,money,turn,vol,status=[read(k) for k in ['close','qfq_close','money','turnover_rate','volume','vendor_trade_status']]
    events=pd.read_parquet(PRIVATE/'suspensions/daily.parquet').query("suspend_type=='S'").copy()
    events['instrument']=events.ts_code.str[-2:]+events.ts_code.str[:6]
    susp=events.assign(date=pd.to_datetime(events.trade_date),v=True).pivot_table(index='date',columns='instrument',values='v',aggfunc='any').reindex_like(close).eq(True)
    suspended=susp | status.eq(0)
    open_status=read('opening_trade_status_v2')
    confirmed_zero=money.eq(0)&vol.eq(0)&open_status.eq(1)
    tape=money.gt(0)|vol.gt(0)|confirmed_zero
    valid=(~suspended)&close.gt(0)&tape
    amt=(money/1e6).where(valid&money.ge(0))
    turnover=turn.where(valid&turn.ge(0))
    cap=caps(close,vol,turn,pool)
    raw=close.pct_change(fill_method=None)
    factor=adj/close
    ordinary=factor.pct_change(fill_method=None).abs().lt(1e-9)
    total=raw.where(ordinary)
    actions=pd.read_parquet(D2/'corporate_actions.parquet').dropna(subset=['ex_date'])
    dates=close.index; cols=close.columns
    actions=actions[actions.ex_date.isin(dates)&actions.instrument.isin(cols)]
    # Suppress vendor-flagged ex-dates until implementation terms were published.
    for row in actions.itertuples():total.at[row.ex_date,row.instrument]=np.nan
    for code in cols:
        rows,unknown=terms(code,close[code],adj[code])
        payouts={}
        for row in rows:
            cash,shares=payouts.get(row.date,(0.,0.))
            payouts[row.date]=(cash+row.cash_div_tax,shares+row.stk_div)
        for date,(cash,shares) in payouts.items():
            i=dates.get_loc(date)
            if i:total.at[date,code]=(close.at[date,code]*(1+shares)+cash)/close.at[dates[i-1],code]-1
        for date in unknown:total.at[date,code]=np.nan
    rights=pd.read_parquet(D2/'rights_issues.parquet')
    for row in rights[rights.ex_date.isin(dates)&rights.instrument.isin(cols)].itertuples():
        total.at[row.ex_date,row.instrument]=np.nan
    pair=valid & valid.shift(1,fill_value=False)
    impact=total.where(pair).abs().div(amt.where(amt>0))
    def roll(x,stat):
        v=getattr(x.rolling(20,min_periods=15),stat)()
        v.iloc[:19]=np.nan
        return v
    return {**dict(zip(RAW,[roll(amt,'std'),roll(turnover,'std'),roll(impact,'mean'),roll(amt,'mean'),roll(turnover,'mean')])),
            'free_cap':cap,'turnover_sd20_free':roll((amt*1e6)/cap,'std'),
            'suspended':suspended,'missing_quote':(~suspended)&(close.isna()|money.isna()|turn.isna()),
            'confirmed_zero':valid&confirmed_zero,'missing_action_return':pair & total.isna(),
            **{k:x.notna().rolling(20,min_periods=20).sum() for k,x in [('n_amount',amt),('n_turn',turnover),('n_return',impact)]}}
def attach(g,fields):
    g=g.copy()
    for k,x in fields.items():g[k]=take(x,g)
    groups=g.groupby('signal_date')[RAW]
    ranks=groups.rank(method='average');count=groups.transform('count')
    g[RANK]=((ranks/(1+count)-.5).where(count>=30)).to_numpy()
    return g
def build(pool):
    base=PRIVATE if pool=='300' else WIDE
    fields=raw_features(base,pool)
    eligible=pd.read_parquet(E44/('300.parquet' if pool=='300' else '800.parquet'),columns=KEY+NINE+['in300','vol20'],filters=None if pool=='300' else [('in300','=',False)])
    weekly=pd.read_parquet(PRIVATE/'features.parquet',columns=KEY+NINE+['score_eligible','vol20']).query('score_eligible') if pool=='300' else pd.read_parquet(WIDE/'wide_features.parquet',columns=KEY+NINE+['weekly_ok','in300','vol20'],filters=[('weekly_ok','=',True),('in300','=',False)])
    weeks=pd.read_parquet(PRIVATE/'features.parquet',columns=['signal_date']).signal_date.unique()
    weekly=weekly[weekly.signal_date.isin(weeks)]
    for freq,g in [('train',weekly),('daily',eligible)]:
        g=attach(g,fields)
        write(g[KEY+list(fields)+RANK],f'f0_{pool}_{freq}')
        grouped=g.groupby('signal_date')
        audit=grouped[RAW+RANK].agg(['count','min','median','max','std'])
        for q in [.05,.95]:
            qu=grouped[RAW+RANK].quantile(q)
            for k in qu: audit[k,f'q{q}']=qu[k]
        for k in ['confirmed_zero','suspended','missing_quote','missing_action_return']:audit[k,'days']=grouped[k].sum()
        audit['eligible','n']=grouped.size()
        audit.to_csv(OUT/f'f0_coverage_{pool}_{freq}.csv')
        corr=grouped[RAW[:3]+NINE+['free_cap','adv20_raw','vol20','turnover_sd20_free']].corr(method='spearman')
        corr.loc[(slice(None),RAW[:3]),:].to_csv(OUT/f'f0_correlations_{pool}_{freq}.csv')
    print('F0',pool,flush=True)
if __name__=='__main__':
    for pool in ['300','mid']:build(pool)

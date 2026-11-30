from context46 import *
from core42 import monthly


def contrasts(name, frame):
    """Equal monthly pairs; block starts restricted to each segment's calendar grid."""
    rng=np.random.default_rng(4601)
    rows=[]
    draws=[]
    retained=[]
    dropped=[]
    values=[]
    for stage,part in frame.groupby('stage',sort=True):
        g=part.set_index('month').delta.sort_index()*10000
        g.index=pd.PeriodIndex(g.index,freq='M')
        g=g.reindex(pd.period_range(g.index.min(),g.index.max(),freq='M'))
        v=g.to_numpy()
        good=np.isfinite(v)
        if len(v)<3 or not np.convolve(good.astype(int),np.ones(3,int),'valid').max()==3:
            raise ValueError((name,stage,'insufficient consecutive months'))
        start=rng.integers(0,len(v)-2,size=(10000,(len(v)+2)//3))
        sample=v[(start[:,:,None]+np.arange(3)).reshape(10000,-1)[:,:len(v)]]
        count=np.isfinite(sample).sum(axis=1)
        assert (count>0).all()
        total=np.nansum(sample,axis=1)
        strongest=g.nlargest(3)
        rest=g.drop(strongest.index).dropna()
        def row(stage, real, boot, rest, dropped):
            lo,hi=np.quantile(boot,[.025,.975])
            return dict(comparison=name,stage=stage,n=len(real),bp=np.mean(real),lower=lo,upper=hi,drop3=np.mean(rest),dropped=' '.join(map(str,dropped)))
        rows.append(row(stage,g.dropna(),total/count,rest,strongest.index))
        retained.extend(rest);dropped.extend(strongest.index);values.extend(g.dropna())
        draws.append((total,count))
    rows.append(row('all',values,sum(x for x,_ in draws)/sum(n for _,n in draws),retained,dropped))
    return rows


def run():
    res=[];pairs=[]
    def record(name,g):
        pairs.append(g.assign(comparison=name))
        res.extend(contrasts(name,g))
    m=pd.read_csv(RESULT/'months.csv')
    for fee,g in m.groupby('fee'):
        p=g.pivot(index=['scope','month'],columns='arm',values='net').rename_axis(['stage','month'])
        for a,b in [('H5_T30','H5_T10'),('H5score_H10_T30','H5_T30'),('H10_T30','H5score_H10_T30'),('H10_T30','H5_T10'),('Rbuf','R0'),('Rbridge','Rbuf')]:
            if a in p:
                record(f'{fee}/{a}-{b}',(p[a]-p[b]).rename('delta').reset_index())
    ind=pd.read_parquet(RESULT/'industry/months.parquet')
    for cal,ix in ind.groupby('calendar'):
        orig=ix[ix.seed==-1].pivot(index=['stage','month'],columns='arm',values='net')
        record(f'I1/{cal}/Ridge-equal',(orig.original-orig.equal).rename('delta').reset_index())
        match=ix[ix.seed!=-1].pivot(index=['stage','month','seed'],columns='arm',values='net')
        d=(match.matched_original-match.peer).groupby(['stage','month']).agg(['mean','count'])
        d.loc[d['count']<100,'mean']=np.nan
        record(f'I1/{cal}/matched-peer',d['mean'].rename('delta').reset_index())
    idx=full_index()
    diagnostics=[];series=[];annual=[];panel=[]
    for scope,group in pd.read_csv(RESULT/'periods.csv').query("fee=='project'").groupby('scope'):
        cores=['Rbuf','H5_T10','H10_T30']
        nav=pd.concat({arm:pd.read_parquet(RESULT/f'books/{arm}/project/{scope}.parquet').nav for arm in cores},axis=1,join='inner')
        end=pd.Timestamp(group.end.max()) # scheduled annual and segment books have strict terminal openings
        assert nav.index[-1]==end
        nav=nav.iloc[:-1].copy()
        nav['market']=idx.loc[nav.index]
        for h,arm in [('H5','H5_T10'),('H10','H10_T30')]:
            nav['mix_'+h]=.7*nav.Rbuf+.3*nav[arm]
        if scope.startswith('seg'):
            panel.append(nav.reset_index().assign(scope=scope))
            slots=m[(m.fee=='project')&(m.scope==scope)&(m.arm=='H5_T10')].month
            lev=nav.groupby(nav.index.to_period('M')).last().pct_change().loc[pd.PeriodIndex(slots,freq='M')]
            lev.index=lev.index.astype(str)
            series.append(lev.assign(stage=scope).reset_index(names='month'))
        returns=nav.pct_change().dropna()
        active=returns.sub(returns.market,axis=0)
        relative=nav.div(nav.market,axis=0)
        for col in nav.columns.drop('market'):
            rel=relative[col]/relative[col].cummax()-1
            diagnostics.append(dict(scope=scope,arm=col,days=len(active),IR=np.sqrt(252)*active[col].mean()/active[col].std(),
                                    TE=np.sqrt(252)*active[col].std(),relative_MDD=rel.min(),
                                    net_close=nav[col].iloc[-1]/nav[col].iloc[0]-1,index_close=nav.market.iloc[-1]/nav.market.iloc[0]-1))
            if not scope.startswith('seg'):
                continue
            annual.append(active[col].rename(col))
    p=pd.concat(panel,ignore_index=True)
    p.to_parquet(RESULT/'mix_daily.parquet',index=False)
    pooled=pd.concat([g.set_index('date').drop(columns='scope').pct_change().dropna() for _,g in p.groupby('scope')])
    active=pooled.sub(pooled.market,axis=0)
    lev=pd.concat(series)
    for col in active.columns.drop('market'):
        diagnostics.append(dict(scope='all',arm=col,days=len(active),IR=np.sqrt(252)*active[col].mean()/active[col].std(),TE=np.sqrt(252)*active[col].std(),
                                relative_MDD=min(r['relative_MDD'] for r in diagnostics if r['arm']==col and r['scope'].startswith('seg'))))
    for arm in ['H5_T10','H10_T30']:
        sub=lev.select_dtypes('number').sub(lev.market,axis=0)
        diagnostics.append(dict(scope='all',arm='corr_Rbuf_'+arm,daily_active_corr=active.Rbuf.corr(active[arm]),monthly_active_corr=sub.Rbuf.corr(sub[arm])))
    record('M1/mix_H10-mix_H5',lev.assign(delta=lev.mix_H10-lev.mix_H5)[['stage','month','delta']])
    lev.to_csv(RESULT/'mix_months.csv',index=False)
    pd.DataFrame(diagnostics).to_csv(RESULT/'mix_metrics.csv',index=False)
    pd.concat(pairs).to_csv(RESULT/'paired_months.csv',index=False)
    pd.DataFrame(res).to_csv(RESULT/'contrasts.csv',index=False)


if __name__=='__main__':
    run()

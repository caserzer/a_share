from common import *
from books import windows
from account_summary44 import total_return_indices,period
from gate import gate_series
import json

def sample(g):
    rng=np.random.default_rng(4501); draws=np.zeros(10000)
    for _,d in g.groupby('segment'):
        months=pd.PeriodIndex(d.month,freq='M').asi8
        for v in np.split(d.bp.to_numpy(),np.where(np.diff(months)!=1)[0]+1):
            if len(v)<3:return [np.nan]*4
            ix=(rng.integers(len(v)-2,size=(10000,(len(v)+2)//3))[:,:,None]+np.arange(3)).reshape(10000,-1)[:,:len(v)]
            draws+=v[ix].sum(axis=1)
    return np.percentile(draws/len(g),[1.25,2.5,97.5,98.75])

def main():
    m=market(False); idx=total_return_indices()['300'];months=[];stats=[];daily_gate=[]
    base=OUT/'books'
    for name,start,end in windows(m):
        for fee in ('paper','zero','project'):
            equal=pd.read_parquet(base/'equal'/fee/f'{name}.parquet')
            frames={p.name:pd.read_parquet(p/fee/f'{name}.parquet') for p in base.iterdir() if p.is_dir()}
            if name.startswith('seg'):
                random_path=EP/f'outputs/accounts/alpha101/300/h5/H5/Top10/random/{fee}/daily_{name[-1]}.parquet'
                random=pd.read_parquet(random_path)
                months.append(monthly(random,m.days).drop(str(pd.Timestamp(end).to_period('M')),errors='ignore').reset_index().assign(arm='original_random',fee=fee,segment=name[-1]))
                all_gate=pd.read_parquet(OUT/f'gate_{name[-1]}_{fee}.parquet')
                frames['fixed75']=all_gate.query('account==75').drop(columns='account')
                gate=gate_series(m);match=int(round(pd.read_csv(OUT/'B1.csv').set_index(['fee','segment']).loc[(fee,name[-1]),'fraction']*100))
                nav=all_gate.pivot(columns='account',values='nav')
                d=nav.pct_change().loc[start:end].iloc[1:-1]
                ds=pd.DataFrame(dict(index_return=idx.pct_change().loc[d.index],gate_fraction=gate[m.days.get_indexer(d.index)],dynamic=d[101],matched=d[match],fixed75=d[75],full=d[100]))
                for a,label in [(101,'dynamic'),(match,'matched'),(75,'fixed75'),(100,'full')]:
                    ds[label+'_exposure']=(1-all_gate.query('account==@a').cash/ nav[a]).reindex(ds.index)
                ds['missed_upside_vs_full']=(ds.index_return>0)&(ds.dynamic<ds.full)
                daily_gate.append(ds.assign(segment=name[-1],fee=fee))
            for key,d in frames.items():
                if name.startswith('seg'):
                    month=monthly(d if 'crossed' in d else d.assign(crossed=0),m.days)
                    if d.index[-1]==pd.Timestamp(end):month=month.drop(str(pd.Timestamp(end).to_period('M')),errors='ignore')
                    months.append(month.reset_index().assign(arm=key,fee=fee,segment=name[-1]))
                if key=='fixed75':continue
                zero=pd.read_parquet(base/key/'zero'/f'{name}.parquet')
                ans=period(d,d.index[0],d.index[-1],equal,zero,idx,pd.Timestamp(end),m.days)
                ans.update(buy_fee=d.buy.sum()*FEE[fee][0],sell_fee=d.sell.sum()*FEE[fee][1],scheduled_end=end,ending_positions=int(d.positions.iloc[-1]),next_missing_day=m.days[m.days.get_loc(d.index[-1])+1] if d.index[-1]<pd.Timestamp(end) else pd.NaT)
                stats.append(dict(arm=key,fee=fee,window=name,**ans))
    stats=pd.DataFrame(stats)
    stats[stats.window.str.isdigit()].to_csv(OUT/'annual.csv',index=False);stats[~stats.window.str.isdigit()].to_csv(OUT/'segments.csv',index=False)
    ref=pd.read_csv(EP/'extensions/annual_reset_alpha101_h5/annual.csv')
    for arm in ('state','rolling','equal'):
        got=stats.query("arm==@arm and fee=='paper' and window.str.isdigit()",engine='python').sort_values('window')
        np.testing.assert_allclose(ref[arm+'_net'],got.net,rtol=0,atol=1e-10)
    pd.concat(daily_gate).to_parquet(OUT/'gate_dates.parquet')
    mm=pd.concat(months,ignore_index=True);mm.to_parquet(OUT/'months.parquet')
    contrasts=[('A1','A1_ref'),('A1','state'),('A1','rolling'),('A1','equal'),('A1','A2_zero'),('A1_rolling','A2_zero_rolling'),('A1_rolling','A1_ref_rolling'),('A1','A1_rolling'),('A1_ref','A1_ref_rolling'),('A2_zero','A2_zero_rolling'),('A2_project','A2_paperbridge'),('A2_paperbridge','A1'),('B2','B1'),('B2','fixed75'),('B1','fixed75'),('B1','state'),('C1','state'),('C2','C2_ref'),('C3','state'),('C3','fixed_all'),('D1_all_nearest','D1_recent_nearest'),('D1_all_nearest','D1_all_random'),('D1_recent_nearest','D1_recent_random'),('D1_recent_nearest','state'),('D1_recent_random','original_random'),('A1_ref','state'),('E1','E_ref'),('E_ref','state'),('AB1','A1'),('AB1','B1'),('AB1','state'),('IC_gate','A1_ref'),('AB1','IC_gate'),('ABE1','ABE_ref'),('ABE1','AB1'),('ABE_ref','AB1')]
    for k in [2,3,4]:
        for control in ['base','raw','random']:contrasts.append((f'D{k}_all_nearest',f'D{k}_all_{control}'))
    rows=[];paired=[]
    for fee,grp in mm.groupby('fee'):
        w=grp.pivot(index=['segment','month'],columns='arm',values='net')
        ds={a+' - '+b:w[a]-w[b] for a,b in contrasts}
        for title,(a,b,c,d) in {'AB1_interaction':('AB1','A1','B1','state'),'AB1_IC_interaction':('AB1','A1','IC_gate','A1_ref'),'D1_interaction':('D1_all_nearest','D1_all_random','D1_recent_nearest','D1_recent_random'),'A2_interaction':('A1','A1_rolling','A1_ref','A1_ref_rolling'),'A2_zero_interaction':('A2_zero','A2_zero_rolling','A1_ref','A1_ref_rolling')}.items():ds[title]=w[a]-w[b]-w[c]+w[d]
        for label,v in ds.items():
            g=(v.dropna()*10000).rename('bp').reset_index()
            best=g.groupby('segment').bp.nlargest(3).index.get_level_values(1)
            g['removed']=g.index.isin(best);paired.append(g.assign(contrast=label,fee=fee))
            for seg,group in [('all',g),*g.groupby('segment')]:
                lo975,lo95,hi95,hi975=sample(group) if label=='A1 - A1_ref' else [np.nan]*4
                rows.append(dict(fee=fee,contrast=label,segment=seg,months=len(group),mean_bp=group.bp.mean(),positive_months=(group.bp>0).sum(),trimmed_bp=group.loc[~group.removed,'bp'].mean(),removed=','.join(group.loc[group.removed,'month']),lo975=lo975,lo95=lo95,hi95=hi95,hi975=hi975))
    pd.DataFrame(rows).to_csv(OUT/'contrasts.csv',index=False);pd.concat(paired).to_parquet(OUT/'paired_months.parquet')
if __name__=='__main__':main()

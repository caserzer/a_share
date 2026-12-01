from paths47 import *
import sys
sys.path.insert(0,str(OLD))
from model import ridge,predict,Transform
def joined(g,pool,freq):
    add=pd.read_parquet(OUT/f'f0_{pool}_{freq}.parquet',columns=KEY+RAW+RANK)
    out=g.merge(add,on=KEY,validate='1:1')
    assert len(out)==len(g)
    return out
def data(pool):
    if pool=='300':
        x=pd.read_parquet(PRIVATE/'features.parquet',columns=KEY+COLS+['score_eligible']).query('score_eligible')
        l=pd.read_parquet(PRIVATE/'labels.parquet',columns=KEY+['target_z','h10','h10_mature'])
        train=x.merge(l,on=KEY,validate='1:1').dropna(subset=['target_z']).sort_values(['signal_date','h10','instrument'])
    else:
        train=pd.read_parquet(WIDE/'wide_features.parquet',filters=[('in300','=',False),('weekly_ok','=',True)])
        weeks=pd.read_parquet(PRIVATE/'features.parquet',columns=['signal_date']).signal_date.unique()
        train=train[train.signal_date.isin(weeks)&train.h10.notna()].sort_values(KEY)
        train['h10_mature']=DAYS[train.exit_idx]
    y=train.groupby('signal_date').h10
    train['target_rank']=y.rank()/(y.transform('size')+1)-.5
    filt=[('signal_date','>=',pd.Timestamp('2021-01-08'))]
    if pool!='300':filt.append(('in300','=',False))
    daily=pd.read_parquet(E44/('300.parquet' if pool=='300' else '800.parquet'),filters=filt)
    if pool=='300':
        ref=pd.read_parquet(ep(42)/'state/results/scores.parquet',columns=KEY+['R'],filters=filt[:1])
        daily=ref.merge(daily,on=KEY,validate='1:1')
        assert len(daily)==len(ref)
    else:
        ref=pd.read_parquet(next(ep(40).glob('lightgbm/followup/csi800_69/results/scores.parquet')),columns=KEY)
        daily=daily.merge(ref,on=KEY,validate='1:1')
        mem=pd.read_parquet(PRIVATE/'daily_members.parquet').reindex(columns=pd.read_parquet(WIDE/'daily_members.parquet',columns=None).columns,fill_value=False)
        assert not take(mem,daily).any() and not take(mem,train).any()
    return joined(train,pool,'train'),joined(daily,pool,'daily')
def fits(pool):
    train,daily=data(pool)
    rows=[]; audits=[]
    refrows=pd.read_csv(OLD/'outputs/folds.csv').query("model=='RANK_MSE_78'").set_index('fold')
    for q,g in daily.groupby(daily.signal_date.dt.to_period('Q')):
        fit=train[(train.h10_mature<q.start_time)&(train.signal_date<q.start_time)]
        if pool=='300':assert len(fit)==refrows.at[str(q),'train_rows']
        s=g[KEY+['entry_idx','h10','m10','mom20','ret_lag0','turnover_rel20','amihud20']].copy()
        models={}
        for arm,extra in (ARMS if pool=='300' else {k:ARMS[k] for k in ['A','B']}).items():
            cols=COLS+extra
            model=ridge(fit,cols,'target_rank')
            models[arm]=model
            s[arm]=predict(g[cols],model)
            info=dict(pool=pool,quarter=str(q),arm=arm,training_rows=len(fit),training_dates=fit.signal_date.nunique(),first_training=fit.signal_date.min(),latest_maturity=fit.h10_mature.max(),score_rows=len(g),all_missing=' '.join(fit[cols].columns[fit[cols].isna().all()]))
            if arm=='A' and pool=='300':
                info['score_error']=(s.A-g.R).abs().max()
                assert info['score_error']<=1e-10,info
            if arm=='B':
                altfit=fit[cols+['target_rank']].copy()
                altfit[extra]*=2
                alt=ridge(altfit,cols,'target_rank')
                v=g[cols].copy();v[extra]*=2
                info['rank_mapping_prediction_error']=np.max(abs(predict(v,alt)-s.B))
                tx=Transform().fit(fit[cols]);ta=Transform().fit(altfit[cols])
                info['rank_mapping_x_error']=np.max(abs(tx.transform(g[cols])-ta.transform(v)))
                assert max(info['rank_mapping_prediction_error'],info['rank_mapping_x_error'])<=1e-15
            audits.append(info)
        path=OUT/'models'/pool
        path.mkdir(parents=True,exist_ok=True)
        (path/(str(q)+'.json')).write_text(json.dumps(models))
        if pool=='mid':
            transfer=json.loads((OUT/'models/300'/(str(q)+'.json')).read_text())
            for arm in ['A','B','B_raw']:
                s['transfer_'+arm]=predict(g[transfer[arm]['columns']],transfer[arm])
            for k in RAW[:3]:
                m=transfer['B_raw'];i=m['columns'].index(k)
                audits.append(dict(pool=pool,quarter=str(q),arm='transfer_B_raw_scale_'+k,raw_mean=g[k].mean(),raw_sd=g[k].std(ddof=0),source_mean=m['mean'][i],source_sd=m['sd'][i]))
        rows.append(s)
    write(pd.concat(rows),f'scores_{pool}')
    pd.DataFrame(audits).to_csv(OUT/f'folds_{pool}.csv',index=False)
if __name__=='__main__':
    fits(sys.argv[1])

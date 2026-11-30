"""Append observed market inputs to the frozen CSI300 matrices and calculate current signal features."""
from context46 import *
import json,gzip,warnings,hashlib
from pathlib import Path
from equity46 import book43
from features import compute
from signal_engine import panel
from prepare_signals import COLS
sys.path.insert(0,str(E44/'alpha101'))
import materialize
from formula_engine import Engine
sys.path.insert(0,str(next(PENDING.glob('30_*/src'))))
from v5_factors import parse_factors


def matrix(signal):
    base=RUN/'forward/input_checks'/signal
    dst=RUN/'forward/preparation'/signal
    dst.mkdir(parents=True,exist_ok=True)
    priv=next(PENDING.glob('36_*/private'))
    cutoff=pd.Timestamp('2026-10-09')
    ix=json.loads(gzip.decompress((base/'supplement/index.json.gz').read_bytes()))['data']
    ix=pd.DataFrame(ix['items'],columns=ix['fields'])
    ix=ix.set_index(pd.to_datetime(ix.trade_date)).close.sort_index()
    before=pd.read_parquet(priv/'market.parquet').close.loc[:cutoff]
    ix=pd.concat([before,ix[ix.index>cutoff]])
    assert ix.index[-1]==pd.Timestamp(signal) and ix.index.is_unique
    days=ix.index
    hist_member=pd.read_parquet(priv/'daily_members.parquet').loc[:cutoff]
    member_files=sorted((base/'membership').glob('*.csv'))
    updates={}
    for file in member_files:
        f=pd.read_csv(file)
        names=f.code.str.replace('.','',regex=False).str.upper().tolist()
        assert len(set(names))==300 and f.updateDate.nunique()==1
        key=pd.Timestamp(f.updateDate.iloc[0])
        if key in updates:assert set(updates[key])==set(names)
        updates[key]=names
    symbols=hist_member.columns.union(pd.Index(sorted(set().union(*updates.values()))),sort=False)
    member=hist_member.reindex(index=days,columns=symbols).astype('boolean')
    for day,names in sorted(updates.items()):
        member.loc[day:,:]=False
        member.loc[day:,names]=True
    assert not member.loc[days>cutoff].isna().any().any() and member.loc[days>cutoff].sum(axis=1).eq(300).all()
    member=member.fillna(False).astype(bool)
    fields=['open','high','low','close','volume','money','turnover_rate']
    keys=fields+['qfq_'+k for k in fields[:4]]
    mats={k:pd.read_parquet(priv/(k+'.parquet')).loc[:cutoff].reindex(index=days,columns=symbols) for k in keys}
    obs=[]
    bar_dir=base/'bars'
    receipt=json.loads((bar_dir/'receipt.json').read_text())
    if any('error' in r for r in receipt['bars']+receipt['factors']):
        raise ValueError('market sources incomplete')
    for sym in sorted(set().union(*updates.values())):
        raw=pd.read_csv(bar_dir/(sym+'.csv.gz'),parse_dates=['date']).set_index('date')
        assert raw.index.is_unique and raw.adjustflag.eq(3).all()
        raw=raw.rename(columns={'turn':'turnover_rate','amount':'money'})
        f=parse_factors(gzip.decompress((bar_dir/(sym+'.js.gz')).read_bytes()),sym)
        f=f.set_index('date').qfq_divisor.reindex(raw.index,method='ffill')
        # Rebase each appended series to the frozen price scale at the boundary.
        old=mats['qfq_close'][sym].dropna().loc[:cutoff]
        overlap=old.index.intersection(raw.index)
        if len(overlap):
            bridge=overlap[-1]
            scale=old.at[bridge]/(raw.close.at[bridge]/f.at[bridge])
            assert np.isfinite(scale) and scale>0
        else:
            scale=1.
        for k in fields[:4]:
            raw['qfq_'+k]=raw[k].where(raw[k]>0)/f*scale
        ext=raw[raw.index>cutoff]
        for k in keys:
            mats[k].loc[ext.index,sym]=ext[k]
        obs.append(dict(instrument=sym,anchor=overlap[-1] if len(overlap) else pd.NaT,scale=scale,rows=len(ext),latest=ext.index.max(),last_status=ext.tradestatus.iloc[-1]))
    pd.DataFrame(obs).to_csv(dst/'price_anchors.csv',index=False)
    return mats,member,ix,dst,base


def run(signal):
    mats,member,ix,dst,base=matrix(signal)
    dates=ix.index;symbols=member.columns
    test_start=pd.Timestamp('2026-10-09')
    # Include the same original sample start when evaluating rolling pandas statistics.
    r=mats['qfq_close'].pct_change(fill_method=None).where(member)
    states=pd.DataFrame(dict(index_ret20=ix/ix.shift(20)-1,index_vol20=ix.pct_change(fill_method=None).rolling(20).std(ddof=0),
                             breadth=(r>0).where(r.notna()).mean(axis=1),dispersion=r.std(axis=1,ddof=0)),index=dates)
    states.to_parquet(dst/'states.parquet')
    c=mats['qfq_close']
    eligible=member & c.gt(0).rolling(61).sum().eq(61) & (c.shift(5)/c.shift(60)).ne(1) & (c/c.shift(5)).ne(1)
    recent=dates>=pd.Timestamp('2026-07-01')
    keys=['qfq_'+k for k in ['close','open','high','low']]+['volume','money','turnover_rate']
    features=compute(*[mats[k].loc[recent] for k in keys],member.loc[recent],ix.loc[recent])
    xs=r.sub(r.mean(axis=1),axis=0).div(r.std(axis=1,ddof=0).where(r.count(axis=1)>=100),axis=0)
    for k in range(20):
        features[f'xsret_lag{k}']=xs.shift(k).loc[recent]
    i,j=np.where(eligible & (dates>=test_start)[:,None])
    fd=pd.DataFrame({k:features[k].reindex(dates).to_numpy()[i,j] for k in COLS})
    fd=fd.assign(signal_date=dates[i],instrument=symbols[j])
    fd=fd[fd[COLS].notna().sum(axis=1)>=.8*len(COLS)]
    previous_r=pd.read_parquet(E44/'outputs/features/r78/300.parquet',filters=[('signal_date','=',test_start)])
    same=fd.merge(previous_r,on=['signal_date','instrument'],suffixes=('','_old'),validate='1:1')
    assert len(same)==len(previous_r)==sum(fd.signal_date==test_start)
    # R78 features are ratios; tiny floating point differences from rolling start are immaterial.
    np.testing.assert_allclose(same[COLS],same[[k+'_old' for k in COLS]],rtol=1e-8,atol=1e-9,equal_nan=True)
    fd.to_parquet(dst/'r78.parquet',index=False)
    m=mats
    fields={k:m[k].where(m[k]>0) for k in ['open','close','volume','money','high','low']}
    fields['returns']=m['qfq_close'].pct_change(fill_method=None)
    fields['vwap']=fields['money']/fields['volume']
    fields['cap']=materialize.cap_panel(dates,symbols)
    cb=pd.read_parquet(base/'supplement/basic.parquet')
    cb['symbol']=cb.ts_code.str[-2:]+cb.ts_code.str[:6]
    mc=cb.pivot(index='trade_date',columns='symbol',values='total_mv')*10000
    mc.index=pd.to_datetime(mc.index)
    use=dates[dates>test_start]
    fields['cap'].loc[use]=mc.reindex(index=use,columns=symbols).values
    groups=materialize.categories(dates,symbols)
    new=pd.read_parquet(base/'supplement/members.parquet')
    new['symbol']=new.ts_code.str[-2:]+new.ts_code.str[:6]
    for lv,key in [('l1','sector'),('l2','industry'),('l3','subindustry')]:
        name='indclass.'+key
        for day in use:
            ds=day.strftime('%Y%m%d')
            active=new[(new.in_date<ds)&(new.out_date.fillna('99999999')>ds)][['symbol',lv+'_code']].drop_duplicates()
            unique=active[~active.symbol.duplicated(keep=False)].set_index('symbol')[lv+'_code'].reindex(symbols)
            groups[name].loc[day]=pd.factorize(unique)[0]
    fields.update(groups)
    ixrow=dates.get_indexer(fd.signal_date);ixcol=symbols.get_indexer(fd.instrument)
    engine=Engine(fields,member)
    folds=[pd.read_parquet(RESULT/f'folds_h{h}.parquet').iloc[-1] for h in [5,10]]
    assert all(f.quarter==str(pd.Timestamp(signal).to_period('Q')) for f in folds)
    names=sorted(set().union(*(f.candidates for f in folds)))
    al=fd[['signal_date','instrument']].copy()
    for name in names:
        val=engine.eval(materialize.PAPER[name]).to_numpy()[ixrow,ixcol]
        al[name]=np.where(np.isfinite(val)&(abs(val)<=np.finfo('f4').max),val,np.nan).astype('f4')
    ref=pd.read_parquet(E44/'outputs/features/alpha101/300.parquet',filters=[('signal_date','=',test_start)],columns=['signal_date','instrument',*names])
    cmp=al.merge(ref,on=['signal_date','instrument'],suffixes=('','_old'),validate='1:1')
    assert len(cmp)==len(ref)
    err=[]
    for name in names:
        a=cmp[name];b=cmp[name+'_old']
        err.append(dict(factor=name,missing_mismatch=(a.isna()!=b.isna()).sum(),max_error=(a-b).abs().max()))
        np.testing.assert_allclose(a,b,atol=1e-10,rtol=0,equal_nan=True)
    pd.DataFrame(err).to_csv(dst/'factor_overlap.csv',index=False)
    al.to_parquet(dst/'alpha101.parquet',index=False)
    m['qfq_open'].loc['2026-07-01':].to_parquet(dst/'label_opens.parquet')
    print(signal,len(al),len(names),flush=True)


if __name__=='__main__':
    warnings.filterwarnings('ignore',category=RuntimeWarning)
    run(sys.argv[1])

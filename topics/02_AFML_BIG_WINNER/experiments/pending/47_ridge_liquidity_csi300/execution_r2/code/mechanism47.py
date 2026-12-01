from paths47 import *
import gzip
def sectors(symbols):
    base=Path.home()/'.cache/a_share/ep32'
    old=pd.read_parquet(base/'extension_v2/sources/legacy_members.parquet').query("level=='L2'")
    cat=pd.read_parquet(base/'extension_v2/sources/legacy_catalog.parquet').query("level=='L2'")
    f=RUN/'sources/ep46_followup_v2/sources/index_classify/SW2014.json.gz'
    body=json.loads(gzip.decompress(f.read_bytes()))['data']
    l1=pd.DataFrame(body['items'],columns=body['fields'])
    link=cat.merge(l1[['industry_code','industry_name']],left_on='parent_code',right_on='industry_code',suffixes=('','_l1'),validate='m:1')
    assert len(link)==len(cat)
    old=old.merge(link[['index_code','industry_name_l1']],validate='m:1').rename(columns={'con_code':'ts_code','industry_name_l1':'sector'})
    new=pd.read_parquet(base/'industry_v1/members.parquet').rename(columns={'l1_name':'sector'})
    names=np.array(['未知',*sorted(set(old.sector)|set(new.sector))]);lookup={v:i for i,v in enumerate(names)}
    d=np.zeros((len(DAYS),len(symbols)),np.int16)
    for frame,lower,upper in [(old,0,DAYS.searchsorted('2021-12-01')),(new,DAYS.searchsorted('2022-01-01'),len(DAYS))]:
        for r in frame[['ts_code','in_date','out_date','sector']].drop_duplicates().itertuples():
            code=r.ts_code[-2:]+r.ts_code[:6]
            if code not in symbols or pd.isna(r.in_date):continue
            a=max(lower,DAYS.searchsorted(pd.Timestamp(r.in_date),side='right'))
            b=min(upper,DAYS.searchsorted(pd.Timestamp(r.out_date)) if pd.notna(r.out_date) else upper)
            if a<b:
                v=d[a:b,symbols.get_loc(code)];v[:]=np.where((v==0)|(v==lookup[r.sector]),lookup[r.sector],-1)
    return pd.DataFrame(names[d.clip(min=0)],index=DAYS,columns=symbols)
def audit():
    for pool in SEG:
        base=PRIVATE if pool=='300' else WIDE
        sector=sectors(pd.read_parquet(base/'close.parquet').columns)
        g=pd.read_parquet(OUT/f'f0_{pool}_daily.parquet',columns=KEY+['free_cap','turnover_sd20_raw','turnover_sd20_free'])
        g['sector']=take(sector,g);g['slice']=np.select([g.sector.eq('未知'),g.sector.isin(['银行','非银金融'])],['unknown','financials'],default='nonfinancials')
        paired=g.dropna(subset=['turnover_sd20_free','turnover_sd20_raw']).copy()
        ranks=paired.groupby('signal_date')[['turnover_sd20_free','turnover_sd20_raw']].rank(pct=True)
        paired['change']=ranks.iloc[:,0]-ranks.iloc[:,1];paired['absolute_change']=paired.change.abs()
        paired.groupby(['signal_date','slice']).agg(n=('change','size'),mean_percentile_shift=('change','mean'),mean_abs_percentile_shift=('absolute_change','mean')).to_csv(OUT/f'free_turnover_shift_{pool}.csv')
        if pool=='300':write(g[KEY+['sector']],'asof_sector')
def matching():
    g=pd.read_parquet(OUT/'scores_300.parquet',columns=KEY+['h10'])
    g=g.merge(pd.read_parquet(OUT/'f0_300_daily.parquet',columns=KEY+['free_cap','adv20_raw']),on=KEY,validate='1:1').merge(pd.read_parquet(OUT/'asof_sector.parquet'),on=KEY,validate='1:1')
    g[['cap','adv']]=g.groupby('signal_date')[['free_cap','adv20_raw']].rank(pct=True)
    g=g.set_index(KEY)
    pairs=[];missing=[];coverage=[]
    for seg in [1,2]:
        cols=[];fills=[]
        for arm in ['A','B']:
            folder=OUT/'books/300'/arm/'5000000'/str(seg)
            x=pd.read_parquet(folder/'targets.parquet')
            t=pd.read_parquet(folder/'orders.parquet')
            t['fill']=t.external_shares*t.open
            a=DAYS.get_loc(pd.Timestamp(SEG['300'][seg-1][0]))
            t=t[t.phase==(t.day-a)%10].copy()
            t['signal_date']=DAYS[t.day.astype(int)-1]
            fills.append(t.set_index(KEY)['fill'].rename('fill_'+arm))
            x=x.set_index(['signal_date','instrument'])[['weight','planned_target_cny']].add_suffix('_'+arm)
            cols.append(x)
        dates=cols[0].index.get_level_values(0).unique().intersection(cols[1].index.get_level_values(0).unique())
        change=pd.concat(cols,axis=1).join(pd.concat(fills,axis=1)).fillna(0);change=change[change.index.get_level_values(0).isin(dates)]
        change['delta']=change.weight_B-change.weight_A
        change=change[change.delta.abs()>1e-12].join(g)
        for dt,stocks in change.groupby(level=0):
            s=stocks.droplevel(0).sort_index(ascending=False)
            inc=s[s.delta>0].sort_values('delta',ascending=False,kind='stable');dec=s[s.delta<0].copy()
            used=set();used_positive=set()
            reason={}
            def why(r,other):
                if r.sector=='未知' or pd.isna(r.sector) or pd.isna(r.cap+r.adv):return 'unknown_field'
                group=other[other.sector==r.sector]
                if group.empty:return 'no_same_sector'
                ok=group.dropna(subset=['cap','adv'])
                if ok.empty:return 'unknown_field'
                capok=(ok.cap-r.cap).abs()<=.10;advok=(ok.adv-r.adv).abs()<=.10
                if not capok.any() and not advok.any():return 'both_calipers'
                if not capok.any():return 'cap_gap'
                if not advok.any():return 'adv_gap'
                if not (capok&advok).any():return 'joint_caliper'
                return 'counterparty_used'
            for r in inc.itertuples():
                peer=dec[~dec.index.isin(used)&dec.sector.eq(r.sector)&dec.sector.ne('未知')].copy()
                peer['dc']=(peer.cap-r.cap).abs();peer['da']=(peer.adv-r.adv).abs()
                peer=peer[(peer.dc<=.10)&(peer.da<=.10)].assign(distance=lambda v:v.dc+v.da).sort_values('distance',kind='stable')
                if peer.empty:reason[r.Index]=why(r,dec);continue
                k=peer.index[0];v=peer.iloc[0];used.add(k);used_positive.add(r.Index)
                w=min(r.delta,-v.delta)
                pairs.append((seg,dt,r.Index,k,r.sector,w,v.dc,v.da,r.h10,v.h10,w*(r.h10-v.h10),r.planned_target_cny_B,v.planned_target_cny_A,r.fill_B,v.fill_A,r.fill_A,v.fill_B))
            for r in s.itertuples():
                if r.Index not in used|used_positive:
                    missing.append((seg,dt,r.Index,r.delta,r.planned_target_cny_B-r.planned_target_cny_A,reason.get(r.Index) or why(r,inc if r.delta<0 else dec)))
            coverage.append((seg,dt,inc.delta.sum(),-dec.delta.sum(),len(used)))
    pair=pd.DataFrame(pairs,columns='segment signal_date increase decrease sector pair_weight cap_gap adv_gap h10_in h10_out contribution target_in_cny target_out_cny external_in_cny external_out_cny A_in_external_cny B_out_external_cny'.split())
    write(pair,'m1_pairs')
    orphan=pd.DataFrame(missing,columns='segment signal_date instrument weight_difference planned_difference_cny reason'.split());write(orphan,'m1_unmatched')
    pd.DataFrame(coverage,columns='segment signal_date increase_weight decrease_weight matched_pairs'.split()).to_csv(OUT/'m1_coverage.csv',index=False)
    sums=[]
    for label,mask in [('all',pair.sector.notna()),('financials',pair.sector.isin(['银行','非银金融'])),('ex_finance_pharma',~pair.sector.isin(['银行','非银金融','医药生物']))]:
        v=pair[mask];observed=v.dropna(subset=['contribution'])
        sums.append((label,len(v),len(observed),v.pair_weight.sum(),observed.contribution.sum()/observed.pair_weight.sum() if len(observed) else np.nan,v.external_in_cny.sum(),v.external_out_cny.sum()))
    pd.DataFrame(sums,columns='slice pairs known_h10 matched_weight weighted_h10_spread external_in_cny external_out_cny'.split()).to_csv(OUT/'m1_summary.csv',index=False)
if __name__=='__main__':
    import sys
    (audit if sys.argv[1]=='audit' else matching)()

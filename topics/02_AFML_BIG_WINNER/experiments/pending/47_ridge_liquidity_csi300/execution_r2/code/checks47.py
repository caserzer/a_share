from paths47 import *
def membership():
    store=ep(38)/'three_track/results'
    wide=pd.read_parquet(WIDE/'close.parquet');cols=wide.columns
    raw=pd.read_parquet(store/'effective800.parquet')
    changes=raw[['effective','code']].drop_duplicates()
    changes['instrument']=np.where(changes.code.str.startswith('6'),'SH','SZ')+changes.code
    snaps=changes.assign(member=True).pivot(index='effective',columns='instrument',values='member').eq(True)
    member=snaps.reindex(index=DAYS,method='ffill').reindex(columns=cols,fill_value=False)
    member.loc[DAYS>raw.signal_date.max()]=False
    narrow=pd.read_parquet(PRIVATE/'daily_members.parquet').reindex(columns=cols,fill_value=False)
    rows=[]
    for sample,name in [('scored','scores_mid'),('training_eligible','f0_mid_train'),('daily_eligible','f0_mid_daily')]:
        s=pd.read_parquet(OUT/(name+'.parquet'),columns=KEY)
        s['in800']=take(member,s);s['in300']=take(narrow,s)
        assert s.in800.all() and not s.in300.any()
        g=s.groupby('signal_date').agg(eligible=('instrument','size'),in800=('in800','sum'),overlap_300=('in300','sum'))
        g['member_mid']=(member&~narrow).sum(axis=1).reindex(g.index)
        g['sample']=sample;rows.append(g)
    pd.concat(rows).to_csv(OUT/'membership_mid.csv')
def terminal_gaps():
    rows=[]
    for file in sorted((OUT/'books').glob('*/*/*/*/status.json')):
        z=json.loads(file.read_text())
        if z['status']=='complete':continue
        d=pd.read_parquet(file.parent/'daily.parquet')
        rows.append({**z,'last_nav':None if d.empty else d.nav.iloc[-1],'last_cash':None if d.empty else d.cash.iloc[-1],
                     'uncovered_sessions':z['expected_days']-len(d)})
    pd.DataFrame(rows,columns='pool arm capital seg days expected_days status last last_nav last_cash uncovered_sessions'.split()).to_csv(OUT/'book_gaps.csv',index=False)
if __name__=='__main__':membership();terminal_gaps()

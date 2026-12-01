from paths47 import *
from scipy.stats import rankdata
def corr(x,y):
    return np.corrcoef(x,y)[0,1] if len(x)>=3 and np.std(x)>1e-12 and np.std(y)>1e-12 else np.nan
def run(pool):
    s=pd.read_parquet(OUT/f'scores_{pool}.parquet')
    rows=[];ic=[]
    terms={'mom20_x_turnover':('mom20','turnover_rel20'),'ret0_x_turnover':('ret_lag0','turnover_rel20'),'mom20_x_amihud':('mom20','amihud20')}
    arms=list(ARMS) if pool=='300' else ['A','B','transfer_A','transfer_B']
    for date,g in s.groupby('signal_date'):
        for arm in arms:
            v=g[[arm,'h10']].dropna().to_numpy()
            if not len(v):continue
            ic.append((date,arm,len(v),corr(*v.T),corr(*rankdata(v,axis=0).T)))
        for name,(a,b) in terms.items():
            for track in (['native'] if pool=='300' else ['native','transfer']):
                ab=['A','B'] if track=='native' else ['transfer_A','transfer_B']
                v=g.assign(interaction=g[a]*g[b])[['interaction','h10',*ab,a,b]].dropna()
                if len(v)<5:continue
                y=rankdata(v,axis=0);c=corr(y[:,0],y[:,1])
                controls=np.c_[np.ones(len(y)),y[:,2:4]]
                z=y[:,:2]-controls@np.linalg.lstsq(controls,y[:,:2],rcond=None)[0]
                additive=np.c_[controls,y[:,4:]]
                r=y[:,:2]-additive@np.linalg.lstsq(additive,y[:,:2],rcond=None)[0]
                rows.append((date,track,name,len(v),c,corr(*z.T),corr(*r.T)))
    z=pd.DataFrame(ic,columns='date arm n ic rankic'.split());write(z,'daily_ic_'+pool)
    d=pd.DataFrame(rows,columns='date track term n rankic partial_AB partial_AB_and_main_terms'.split());write(d,'interactions_'+pool)
    d.groupby(['track','term'])[['rankic','partial_AB','partial_AB_and_main_terms']].agg(['count','mean']).to_csv(OUT/f'interactions_{pool}.csv')
    z.groupby('arm')[['ic','rankic']].agg(['count','mean']).to_csv(OUT/f'ic_{pool}.csv')
if __name__=='__main__':
    for pool in SEG:run(pool)

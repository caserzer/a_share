"""Historical index-enhancement reference. Refit both OLS coefficients on every block draw."""
from context46 import *
from statistics46 import contrasts


def regression(sums):
    n,x,y,xx,xy=sums.T
    beta=(xy-x*y/n)/(xx-x*x/n)
    return np.column_stack(((y-beta*x)/n,beta))


def run():
    idx=full_index()
    monthly=pd.read_csv(RESULT/'months.csv')
    rows=[]; paired=[]; bootrows=[]; act=[]
    for fee in ['project','paper']:
        for arm in ['H5_T10','H10_T30','C1']:
            rng=np.random.default_rng(4601)
            samples=[];point=[]
            for scope in ['seg1','seg2']:
                book=pd.read_parquet(RESULT/f'books/{arm}/{fee}/{scope}.parquet')
                nav=book.nav.iloc[:-1]
                r=pd.DataFrame({'y':nav.pct_change(),'x':idx.pct_change(fill_method=None).reindex(nav.index)}).dropna()
                months=monthly.query('fee==@fee and arm==@arm and scope==@scope').month.tolist()
                r['beta60']=r.y.rolling(60).cov(r.x)/r.x.rolling(60).var()
                r['active']=r.y-r.x
                paired.append(r.reset_index().assign(scope=scope,arm=arm,fee=fee))
                terms=r.assign(n=1,xx=r.x**2,xy=r.x*r.y)[['n','x','y','xx','xy']].groupby(r.index.to_period('M')).sum().loc[pd.PeriodIndex(months,freq='M')].to_numpy()
                n=len(terms); choose=(rng.integers(n-2,size=(10000,(n+2)//3))[:,:,None]+np.arange(3)).reshape(10000,-1)[:,:n]
                samples.append(terms[choose].sum(axis=1));point.append(terms.sum(axis=0))
                mon=pd.DataFrame({'stock':nav,'index':idx.loc[nav.index]}).groupby(nav.index.to_period('M')).last().pct_change()
                # Use the actual scheduled prior month-end, including unavailable beta during initial warm-up.
                mon['prior_beta']=r.beta60.groupby(r.index.to_period('M')).agg(lambda x:x.iloc[-1]).shift()
                mon=mon.loc[pd.PeriodIndex(months,freq='M')]
                mon['delta']=mon.stock-mon['index']
                mon['high_beta_up']=(mon.prior_beta.gt(1)&mon['index'].gt(0)).astype('boolean').mask(mon.prior_beta.isna())
                act.append(mon.rename_axis('month').reset_index().assign(arm=arm,fee=fee,stage=scope))
                rows.append(dict(arm=arm,fee=fee,scope=scope,annual_active=252*r.active.mean(),tracking_error=np.sqrt(252)*r.active.std(),
                    IR=np.sqrt(252)*r.active.mean()/r.active.std(),up_capture=r.loc[r.x>0,'y'].mean()/r.loc[r.x>0,'x'].mean(),
                    down_capture=r.loc[r.x<0,'y'].mean()/r.loc[r.x<0,'x'].mean()))
            for scope,s,p in zip(['seg1','seg2','all'],samples+[sum(samples)],point+[sum(point)]):
                lo,hi=np.quantile(regression(s),[.025,.975],axis=0)
                alpha,beta=regression(p[None,:])[0]
                bootrows.append(dict(arm=arm,fee=fee,scope=scope,alpha_daily=alpha,alpha_lo=lo[0],alpha_hi=hi[0],beta=beta,beta_lo=lo[1],beta_hi=hi[1]))
    ms=pd.concat(act,ignore_index=True)
    con=[]
    for (arm,fee),g in ms.groupby(['arm','fee']):
        con.extend(contrasts(f'{fee}/{arm}-H00300',g))
    ms.to_csv(RESULT/'active_months.csv',index=False)
    pd.DataFrame(con).to_csv(RESULT/'active_contrasts.csv',index=False)
    pd.DataFrame(rows).to_csv(RESULT/'active_metrics.csv',index=False)
    pd.DataFrame(bootrows).to_csv(RESULT/'active_ols.csv',index=False)
    pd.concat(paired).to_parquet(RESULT/'active_daily.parquet',index=False)


if __name__=='__main__':
    run()

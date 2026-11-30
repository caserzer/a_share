from common import *
from account_summary44 import total_return_indices
from account44 import run_book,kernel
import json

def gate_series(m):
    close=pd.read_parquet(next(EP.parent.glob('36_*/private/market.parquet'))).close
    weak=close.pct_change(60,fill_method=None).lt(0).reindex(m.days).shift(1,fill_value=False)
    return np.where(weak,.5,1.)

def execute():
    m=market(False);lib=native();orig=kernel()
    scores=pd.read_parquet(SRC/'300.parquet')
    grid=target_grid(m,scores,'state','Top10')
    gate=gate_series(m)
    parity=[]; all_months=[]; info=[]; result=[]
    for seg,span in enumerate(SEG300,1):
        start,end,_=span
        for arm in ['state','rolling','fixed_all','equal']:
            seats='Pool' if arm=='equal' else 'Top10'
            g=target_grid(m,scores,arm,seats)
            d,tr,error=run_book(m,orig,g,span,5,FEE['paper'])
            parent=EP/f'outputs/accounts/alpha101/300/h5/H5/{seats}/{arm}/paper'
            pd.testing.assert_frame_equal(d,pd.read_parquet(parent/f'daily_{seg}.parquet'),check_exact=True)
            pd.testing.assert_frame_equal(tr.reset_index(drop=True),pd.read_parquet(parent/f'trades_{seg}.parquet'),check_exact=True)
            digest=hashlib.sha256()
            for a in g:digest.update(a.view('u1'))
            ref=pd.read_csv(parent/'complete.csv').iloc[0]
            assert digest.hexdigest()==ref.targets_sha256
            v=replay(lib,m,g,start,end,FEE['paper'])
            np.testing.assert_allclose(v,d[FIELDS],atol=1e-12,rtol=1e-12)
            parity.append(dict(segment=seg,arm=arm,days=len(d),transactions=len(tr),error=error,targets=ref.targets_sha256))
        idx=total_return_indices()['300']
        for fee in ['paper','project','zero']:
            daily=[]
            for a in range(102):
                weights=gate if a==101 else np.full(len(m.days),a/100.)
                d=replay(lib,m,grid,start,end,FEE[fee],weights)
                daily.append(d[['nav','cash','fee','buy','sell']].assign(account=a))
            data=pd.concat(daily)
            data.to_parquet(OUT/f'gate_{seg}_{fee}.parquet')
            nav=data.pivot(columns='account',values='nav').dropna()
            cash=data.pivot(columns='account',values='cash').loc[nav.index]
            if nav.index[-1]==pd.Timestamp(end):nav=nav.iloc[:-1]
            levels=idx.loc[nav.index];returns=nav.pct_change();downs=levels.pct_change()<0
            exposure=1-cash.loc[nav.index]/nav
            monthly_rows=[]
            for month, dates in nav.groupby(nav.index.to_period('M')):
                days=dates.index; cal=m.days[m.days.to_period('M')==month]
                if not days.equals(cal) or days[0]==nav.index[0]:continue
                loss=(-returns.loc[days[downs.loc[days]]]).clip(lower=0).mean()
                monthly_rows.append((str(month),len(days),exposure.loc[days].sum().values,loss.values))
            first=pd.Period(monthly_rows[0][0]);last=pd.Period(monthly_rows[-1][0])
            path=nav.loc[m.days[m.days.to_period('M')==first-1][-1]:m.days[m.days.to_period('M')==last][-1]]
            dd=(path/path.cummax()-1).min()
            info.append((seg,fee,monthly_rows,dd))
    pd.DataFrame(parity).to_csv(OUT/'v0.csv',index=False)
    for fee in ['paper','project','zero']:
        rng=np.random.default_rng(4501); draws=[]; ns=[]; valid=True
        for seg,scheme,rows,dd in info:
            if scheme!=fee:continue
            months,n,ex,loss=zip(*rows); n=np.array(n);ex=np.stack(ex);loss=np.stack(loss)
            assert np.isfinite(loss).all() and (np.diff(pd.PeriodIndex(months,freq='M').asi8)==1).all()
            size=len(rows)
            sample=(rng.integers(size-2,size=(10000,(size+2)//3))[:,:,None]+np.arange(3)).reshape(10000,-1)[:,:size]
            count=np.zeros((10000,size));np.add.at(count,(np.arange(10000)[:,None],sample),1)
            def match(count):
                total=count@ex
                distance=abs(total[:,:101]-total[:,[101]])/(count@n)[:,None]
                best=distance.argmin(axis=1)
                avg=count@loss/count.sum(axis=1)[:,None]
                return best,distance[np.arange(len(best)),best],(avg[np.arange(len(best)),best]-avg[:,101])*10000
            best,error,point=match(np.ones((1,size)))
            bs,err,diff=match(count)
            draws.append(diff*size);ns.append(size)
            f=int(best[0]);delta=(loss[:,f]-loss[:,101])*10000
            keep=np.ones((1,size));keep[0,np.argsort(delta)[-3:]]=0
            trimmed=match(keep)
            valid &= bool(point[0]>0 and error[0]<=.005 and dd[101]>=dd[f])
            result.append(dict(fee=fee,segment=str(seg),months=size,fraction=f/100,exposure_error_pp=100*error[0],down_saving_bp=point[0],dd_dynamic=dd[101],dd_matched=dd[f],fixed75_bp=(loss[:,75]-loss[:,101]).mean()*10000,fixed100_bp=(loss[:,100]-loss[:,101]).mean()*10000,trimmed_bp=trimmed[2][0],bootstrap_over_tolerance=(err>.005).mean()))
            all_months.extend(dict(fee=fee,segment=seg,month=mo,saving_bp=v) for mo,v in zip(months,delta))
            pd.DataFrame({'matched_a':bs/100,'exposure_error_pp':err*100,'saving_bp':diff}).to_parquet(OUT/f'B1_draws_{seg}_{fee}.parquet')
        ci=np.percentile(sum(draws)/sum(ns),[1.25,2.5,97.5,98.75])
        part=result[-2:];mean=sum(r['down_saving_bp']*r['months'] for r in part)/sum(ns)
        result.append(dict(fee=fee,segment='all',months=sum(ns),down_saving_bp=mean,lo975=ci[0],lo95=ci[1],hi95=ci[2],hi975=ci[3],candidate=bool(valid and ci[0]>0)))
    pd.DataFrame(result).to_csv(OUT/'B1.csv',index=False);pd.DataFrame(all_months).to_csv(OUT/'B1_months.csv',index=False)
if __name__=='__main__':execute()

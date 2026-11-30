from common import *
from gate import gate_series
from account_summary44 import total_return_indices
from books import windows

def main():
    m=market(False); idx=total_return_indices()['300']
    stats=[]; monthly_loss=[]; occasions=[]; compare=pd.read_csv(OUT/'B1.csv',dtype={'segment':str}); signal=gate_series(m)
    for scheme in ('paper','project','zero'):
        for s,(start,end,_) in enumerate(SEG300,1):
            start,end=pd.to_datetime([start,end]); i,j=m.days.get_indexer([start,end])
            ds=pd.read_parquet(OUT/f'gate_{s}_{scheme}.parquet')
            f=int(round(100*compare.set_index(['fee','segment']).at[(scheme,str(s)),'fraction']))
            na=ds.pivot(columns='account',values='nav');ca=ds.pivot(columns='account',values='cash')
            na['B2']=pd.read_parquet(OUT/f'books/B2/{scheme}/seg{s}.parquet').nav
            ca['B2']=pd.read_parquet(OUT/f'books/B2/{scheme}/seg{s}.parquet').cash
            retained=pd.read_csv(OUT/'B1_months.csv').query('fee==@scheme and segment==@s').month.tolist()
            mask=na.index.to_period('M').astype(str).isin(retained)
            rets=na.pct_change().loc[mask]; exp=(1-ca/na).loc[mask]
            ix=idx.pct_change().reindex(rets.index)
            assert ix.notna().all()
            for k in [75,100,f,101,'B2']:
                nav=na[k].loc[:end]; path=nav.loc[m.days[m.days.to_period('M')==pd.Period(retained[0])-1][-1]:rets.index[-1]]
                draw=path/path.cummax()-1;trough=draw.idxmin();peak=path.loc[:trough].idxmax()
                down=(-rets.loc[ix<0,k]).clip(lower=0).groupby(lambda d:str(d.to_period('M'))).mean()
                for mon,x in down.items():monthly_loss.append((scheme,s,k,mon,x*10000))
                meta=ds.query('account==@k') if k!='B2' else pd.read_parquet(OUT/f'books/B2/{scheme}/seg{s}.parquet')
                stats.append((scheme,s,k,exp[k].mean(),down.mean()*10000,rets.loc[ix>0,k].mean()/ix[ix>0].mean(),rets.loc[ix<0,k].mean()/ix[ix<0].mean(),draw.min(),peak,trough,nav.iloc[-1]-1,meta.fee.sum()))
            for t in na.index:
                z=m.days.get_loc(t)
                if z<=j-5 and scheme=='paper':
                    occasions.append((s,m.days[z-1],t,signal[z],rets.at[t,100]-rets.at[t,101] if t in rets.index and ix[t]>0 else np.nan))
    pd.DataFrame(stats,columns='fee segment account actual_exposure monthly_down_loss_bp up_capture down_capture mdd peak trough segment_return actual_fee'.split()).to_csv(OUT/'gate_risk.csv',index=False)
    z=pd.DataFrame(monthly_loss,columns=['fee','segment','account','month','down_loss_bp'])
    z.to_csv(OUT/'gate_losses.csv',index=False);out=[]
    for (fee,s),v in z.groupby(['fee','segment']):
        arr=v.pivot(index='month',columns='account',values='down_loss_bp')
        for label,series in [('B2_minus_B1_saving',arr[101]-arr['B2']),('B2_minus_75_saving',arr[75]-arr['B2']),('B1_saving',arr[int(round(100*compare.set_index(['fee','segment']).at[(fee,str(s)),'fraction']))]-arr[101])]:
            best=series.nlargest(3);remain=series.drop(best.index)
            trimmed=remain.mean() if label!='B1_saving' else compare.set_index(['fee','segment']).at[(fee,str(s)),'trimmed_bp']
            out.append((fee,s,label,len(series),series.mean(),len(remain),trimmed,','.join(best.index)))
    pd.DataFrame(out,columns='fee segment contrast months mean_bp remaining trimmed_bp removed'.split()).to_csv(OUT/'gate_trim.csv',index=False)
    pd.DataFrame(occasions,columns=['segment','signal','entry','new_sleeve_fraction','full_minus_B1_on_positive_index_day']).to_csv(OUT/'gate_decisions.csv',index=False)
if __name__=='__main__':main()

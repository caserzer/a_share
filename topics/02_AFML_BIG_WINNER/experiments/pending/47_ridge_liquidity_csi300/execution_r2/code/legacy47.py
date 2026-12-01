from paths47 import *
import sys,tempfile
sys.path[:0]=[str(E46/'code'),str(PRIVATE/'vendor')]
from equity46 import book43, read_trace
from stepping import compile_book,StepBook
def run():
    scores=pd.read_parquet(OUT/'scores_300.parquet')
    m=book43.book(False)
    p=book43.pack(m,scores,scores.A)
    refs=E46/'results/books/Rbuf/project'
    sleeve_ref=pd.read_parquet(E46/'results/sleeves_daily.parquet',filters=[('arm','=','Rbuf'),('fee','=','project')])
    report=[]
    with tempfile.TemporaryDirectory() as tmp:
        lib=compile_book(tmp,True,'bridge')
        for seg,(st,en) in enumerate(SEG['300'],1):
            a,b=m.days.get_indexer(pd.to_datetime([st,en]))
            tag=f'seg{seg}'
            tr=Path(tmp)/'trace'
            d=book43.mode_run(m,p,(a,b,b),1,trace=str(tr))
            t=read_trace(tr)
            t=t[(t.old_units!=t.new_units)|(t.target>0)|(t.fee!=0)].reset_index(drop=True)
            frozen=pd.read_parquet(refs/(tag+'.parquet'))
            orders=pd.read_parquet(refs/(tag+'_orders.parquet'))
            pd.testing.assert_frame_equal(t,orders,rtol=0,atol=1e-12)
            pd.testing.assert_frame_equal(d,frozen,rtol=0,atol=1e-8)
            step=StepBook(lib,m,p[0],p[1],a,10,legacy=True,mode=1)
            ref=sleeve_ref[sleeve_ref.scope==tag].sort_values(['date','phase'])
            errors=np.zeros(4); n=0
            for i in range(a,b+1):
                daily,events=step.step(i,b);nav,cash,lots=step.snapshot()
                mark=m.planes[int(i<b)][i]
                stock=np.bincount(lots[:,0].astype(int),weights=lots[:,3]*mark[lots[:,1].astype(int)],minlength=10)
                r=ref.iloc[(i-a)*10:(i-a+1)*10]
                errors=np.maximum(errors,[abs(nav-frozen.nav.iloc[i-a]),np.max(abs(cash-r.cash)),np.max(abs(stock+cash-r.nav)),abs(daily[2]-frozen.fee.iloc[i-a])])
                n+=len(events)
            assert max(errors)<1e-8
            report.append(dict(segment=seg,days=len(d),targets_and_trade_rows=len(t),step_events=n,nav_error=errors[0],sleeve_cash_error=errors[1],sleeve_nav_error=errors[2],fee_error=errors[3]))
    pd.DataFrame(report).to_csv(OUT/'legacy_bridge.csv',index=False)
if __name__=='__main__':run()

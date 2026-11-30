from context46 import *
import tempfile
from account_summary44 import period
from rotation_accounts import check
from afml_big_winner.backtest import staggered
from core42 import monthly, read_trace
import common
sys.path.insert(0,str(E43/'code'))
# The archived EP36 and EP45 both publish a top-level common.py.
sys.modules.pop('common')
sys.path.insert(0,str(next(PENDING.glob('36_*/src'))))
import book43
sys.modules['common']=common
sys.path.insert(0,str(REG/'code'))
from rbridge import prepare_rbridge

ARMS={'H5_T10':(5,5,10),'H5_T30':(5,5,30),'H5score_H10_T30':(5,10,30),'H10_T30':(10,10,30)}


def store_book(arm, fee, scope, daily, orders):
    dest=RESULT/'books'/arm/fee
    dest.mkdir(exist_ok=True,parents=True)
    daily.to_parquet(dest/f'{scope}.parquet',compression='zstd')
    orders.to_parquet(dest/f'{scope}_orders.parquet',index=False,compression='zstd')


def run():
    m=book43.book(False)
    ridge=book43.frozen(False)
    packed=book43.pack(m,ridge,ridge.R)
    prefix, audit=prepare_rbridge(m,packed[0])
    audit.to_csv(RESULT/'ridge_bound.csv')
    grids={h:target_grid(m,pd.read_parquet(RESULT/f'scores_h{h}.parquet'),'score','Pool')[0] for h in (5,10)}
    old=pd.read_parquet(E45/'outputs/scores.parquet',columns=['signal_date','entry_idx','instrument','C1'])
    c1=target_grid(m,old,'C1','Top10')
    checks, months, periods=[],[],[]
    idx=full_index()
    lib=common.native()
    for scope,st,en in windows(m):
        a,b=m.days.get_indexer(pd.to_datetime([st,en]))
        for fee in ('project','paper'):
            eq=pd.read_parquet(E45/f'outputs/books/equal/{fee}/{scope}.parquet')
            arms=list(ARMS)+['C1']+(['R0','Rbuf','Rbridge'] if fee=='project' else [])
            for arm in arms:
                referr=np.nan
                if arm in ('R0','Rbuf'):
                    with tempfile.NamedTemporaryFile() as tr:
                        d=book43.mode_run(m,packed,(a,b,b),int(arm=='Rbuf'),trace=tr.name)
                        t=read_trace(tr.name)
                        t=t[(t.day<=m.days.get_loc(d.index[-1])) & ((t.old_units!=t.new_units)|(t.target>0)|(t.fee!=0))]
                    if scope.startswith('seg'):
                        dest=E43/'outputs/accounts/300/W'/('buf' if arm=='Rbuf' else 'R')
                        ref=pd.read_parquet(dest/'daily.parquet').query('multiple==1')
                        ref=ref[ref.segment==int(scope[-1])].set_index('date')
                        pd.testing.assert_frame_equal(d,ref[d.columns],check_exact=True)
                        pd.testing.assert_frame_equal(t.reset_index(drop=True),pd.read_parquet(dest/scope[-1]/'transactions.parquet').reset_index(drop=True),check_exact=True)
                        referr=0.
                    err=abs(1-(t.flow+t.fee).groupby(t.day).sum().reindex(range(a,a+len(d)),fill_value=0).cumsum().to_numpy()-d.cash).max()
                elif arm=='C1':
                    with tempfile.NamedTemporaryFile() as tr:
                        d=common.replay(lib,m,c1,st,en,FEE[fee],order=tr.name)
                        t=pd.read_csv(tr.name,header=None,names='day phase stock target flow external fee blocked'.split())
                    dest=E45/f'outputs/books/C1/{fee}'
                    pd.testing.assert_frame_equal(d,pd.read_parquet(dest/f'{scope}.parquet'),check_exact=True)
                    pd.testing.assert_frame_equal(t,pd.read_parquet(dest/f'{scope}_orders.parquet'),check_exact=True)
                    referr=0.
                    err=abs(1-(t.flow+t.fee).groupby(t.day).sum().reindex(range(a,a+len(d)),fill_value=0).cumsum().to_numpy()-d.cash).max()
                else:
                    if arm=='Rbridge':
                        ranks,hold,seats,buf=prefix,10,audit.denom.to_numpy(),1.
                    else:
                        h,hold,seats=ARMS[arm]
                        ranks,buf=grids[h],.15
                    d,t=staggered.replay(m,ranks,a,b,FEE[fee],hold=hold,sleeves=hold,denom=seats,buffer=buf)
                    err=check(d,t,m,a,b)
                    if arm=='H5_T10':
                        dest=E45/f'followup_r2/results/books/B10/{fee}'
                        pd.testing.assert_frame_equal(d,pd.read_parquet(dest/f'{scope}.parquet'),atol=1e-10,rtol=0)
                        pd.testing.assert_frame_equal(t,pd.read_parquet(dest/f'{scope}_orders.parquet'),atol=1e-10,rtol=0)
                        referr=abs(d.nav-pd.read_parquet(dest/f'{scope}.parquet').nav).max()
                assert err<1e-8
                store_book(arm,fee,scope,d,t)
                tag=dict(arm=arm,fee=fee,scope=scope)
                checks.append(dict(**tag,days=len(d),expected=b-a+1,last=d.index[-1],cash_nav_error=err,reference_error=referr))
                periods.append(dict(**tag,**period(d,d.index[0],d.index[-1],eq,None,idx,m.days[b],m.days),mean_stocks=d.positions.mean()))
                if scope.startswith('seg'):
                    strict=d.iloc[:-1] if d.index[-1]==m.days[b] else d
                    months.append(monthly(strict,m.days).reset_index().assign(**tag))
        print(scope,flush=True)
    pd.DataFrame(checks).to_csv(RESULT/'book_checks.csv',index=False)
    pd.DataFrame(periods).to_csv(RESULT/'periods.csv',index=False)
    pd.concat(months,ignore_index=True).to_csv(RESULT/'months.csv',index=False)


if __name__=='__main__':
    run()

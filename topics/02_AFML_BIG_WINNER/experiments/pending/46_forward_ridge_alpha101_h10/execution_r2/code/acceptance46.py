from context46 import *
from equity46 import book43
from stepping import StepBook,compile_book
from crossing import clear
from rotation_accounts import check
import tempfile,json


def run():
    m=book43.book(False)
    r=book43.frozen(False)
    raw=book43.pack(m,r,r.R)
    gr=book43.sliced(raw)
    c=pd.read_parquet(E45/'outputs/scores.parquet',columns=['entry_idx','instrument','signal_date','C1'])
    grid=target_grid(m,c,'C1','Top10')
    st=m.days.get_loc(pd.Timestamp('2021-01-11'))
    rows=[]
    with tempfile.TemporaryDirectory() as tmp:
        for arm,h,(ids,den) in [('R0',10,gr),('C1',5,grid)]:
            bk=StepBook(compile_book(tmp,True,arm,legacy_hold=h),m,ids,den,st,h,legacy=True,mode=0)
            df=pd.read_parquet(RESULT/f'books/{arm}/project/seg1.parquet')
            maxerr=0.
            for i in range(st,st+70):
                snap=bk.snapshot()
                path,ev=bk.step(i,st+9999)
                expect=df.iloc[i-st][bk.fields]
                maxerr=max(maxerr,abs(path-expect).max())
                bk.restore(snap)
                path2,ev2=bk.step(i,st+9999)
                np.testing.assert_array_equal(path,path2)
                np.testing.assert_array_equal(ev,ev2)
            assert maxerr<1e-8
            rows.append(dict(arm=arm,restarted_days=70,ordinary_close_error=maxerr))
    # Independent broker allocation from raw post-sleeve orders on identical inputs.
    for core in ['Rbuf','Rbridge']:
        for arm in ['H5_T10','H10_T30']:
            for stage in ['seg1','seg2']:
                legs=[]
                for name,w in [(core,.7),(arm,.3)]:
                    t=pd.read_parquet(RESULT/f'books/{name}/project/{stage}_orders.parquet')
                    t=t.groupby(['day','stock']).flow.sum()*w
                    legs.append(t)
                pair=pd.concat(legs,axis=1).fillna(0)
                same=(pair.iloc[:,0]*pair.iloc[:,1])<0
                expected=.003*pair[same].abs().min(axis=1).sum()
                receipt=pd.read_csv(RESULT/'cross/summary.csv').query('core==@core and satellite==@arm and scope==@stage').iloc[0]
                assert abs(receipt.fixed_saved-expected)<1e-12
                rows.append(dict(arm=core+'+'+arm,scope=stage,fixed_order_cross_error=abs(receipt.fixed_saved-expected)))
    for sale in [0,60]:
        t=np.array([[0.,0.,100.,100.,.1]])
        u=np.array([[0.,0.,-sale,-sale,.002*sale]])
        discounts,volume=clear([(1,t),(1,u)],1)
        assert volume==sale and abs(discounts[0][1][0]-.001*sale)<1e-12 and abs(discounts[1][1][0]-.002*sale)<1e-12
    pd.DataFrame(rows).to_csv(RESULT/'additional_checks.csv',index=False)


if __name__=='__main__':run()

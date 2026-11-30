"""M2 clears the independent leg-external orders, returning each sleeve's own fee saving."""
from context46 import *
from equity46 import book43, prepare_rbridge
from stepping import StepBook,compile_book
import tempfile
from pathlib import Path


def clear(orders,n):
    # Each source book has already crossed opposing sleeves internally.
    flows=[np.bincount(t[:,1].astype(int),weights=t[:,3]*w,minlength=n) for w,t in orders]
    left,right=flows
    crossed=np.where(left*right<0,np.minimum(abs(left),abs(right)),0.)
    savings=[]
    for (w,t),flow in zip(orders,flows):
        symbols=t[:,1].astype(int)
        share=np.divide(crossed,abs(flow),where=flow!=0,out=np.zeros(n))
        ext=t[:,3]*(1-share[symbols])
        credit=t[:,4]*share[symbols]
        savings.append((ext,credit))
    actual=sum(w*(t[:,4]-credit).sum() for (w,t),(_,credit) in zip(orders,savings))
    external=left+right
    expected=.001*np.maximum(0,external).sum()+.002*np.maximum(0,-external).sum()
    np.testing.assert_allclose(actual,expected,atol=1e-12,rtol=0)
    # Internal same-price units cancel at each symbol before passing the external order.
    external_check=sum(np.bincount(t[:,1].astype(int),weights=w*ext,minlength=n)
                       for (w,t),(ext,_) in zip(orders,savings))
    np.testing.assert_allclose(external_check,external,atol=1e-12,rtol=0)
    saved=sum(w*credit.sum() for (w,t),(_,credit) in zip(orders,savings))
    assert abs(saved-.003*crossed.sum())<1e-12
    return savings,float(crossed.sum())


def run():
    m=book43.book(False)
    r=book43.frozen(False)
    packed=book43.pack(m,r,r.R)
    prefix,audit=prepare_rbridge(m,packed[0])
    alpha={h:target_grid(m,pd.read_parquet(RESULT/f'scores_h{h}.parquet'),'score','Pool')[0] for h in [5,10]}
    dest=RESULT/'cross'
    dest.mkdir(exist_ok=True)
    sums=[];days=[];details=[];clock=[]
    with tempfile.TemporaryDirectory() as tmp:
        libs={k:compile_book(tmp,k=='Rbuf',k) for k in ['Rbuf','Rbridge','satellite']}
        for scope,st,en in windows(m):
            a,b=m.days.get_indexer(pd.to_datetime([st,en]))
            for core in ['Rbuf','Rbridge']:
                for h in [5,10]:
                    sat='H5_T10' if h==5 else 'H10_T30'
                    refs=[pd.read_parquet(RESULT/f'books/{arm}/project/{scope}.parquet') for arm in [core,sat]]
                    wts=[.7,.3]
                    fixed=0.;independent_fee=0.;ind_end=0.
                    for feedback in [False,True]:
                        books=[StepBook(libs[core],m,packed[0] if core=='Rbuf' else prefix,packed[1],a,10,legacy=core=='Rbuf',buffer=1.),
                               StepBook(libs['satellite'],m,alpha[h],10 if h==5 else 30,a,h)]
                        saved=0.;real_fee=0.;agg_cash=1.;all_orders=[]
                        for i in range(a,b+1):
                            states=[book.step(i,b) for book in books]
                            orders=list(zip(wts,[x[1] for x in states]))
                            discounts,volume=clear(orders,m.n)
                            nav=cash=fee=0.
                            for leg,(w,book,(v,events),(ext,credit),ref) in enumerate(zip(wts,books,states,discounts,refs)):
                                if not feedback:
                                    np.testing.assert_allclose(v,ref.iloc[i-a][book.fields],rtol=0,atol=1e-10)
                                else:
                                    refunds=np.bincount(events[:,0].astype(int),weights=credit,minlength=book.h)
                                    for phase in np.flatnonzero(refunds):
                                        book.lib.refund(int(phase),refunds[phase])
                                    v[:2]+=credit.sum()
                                    v[2]-=credit.sum()
                                    if scope.startswith('seg') and credit.any():
                                        sel=credit>0
                                        arr=np.column_stack((np.full(sel.sum(),i),np.full(sel.sum(),leg),events[sel,:2],events[sel,3]*w,ext[sel]*w,credit[sel]*w))
                                        all_orders.append(arr)
                                cash+=w*v[1];nav+=w*v[0];fee+=w*v[2]
                                agg_cash-=w*(events[:,2].sum()+v[2])
                            assert abs(cash-agg_cash)<1e-8
                            if feedback and scope.startswith('seg'):
                                mark=m.planes[0 if i==b else 1][i]
                                capital=cash
                                for w,book in zip(wts,books):
                                    _,_,lots=book.snapshot()
                                    capital+=w*np.sum(lots[:,3]*mark[lots[:,1].astype(int)])
                                assert abs(capital-nav)<1e-8
                            real_fee+=fee
                            saved+=.003*volume
                            if scope.startswith('seg'):
                                days.append((scope,core,sat,feedback,m.days[i],nav,cash,fee,volume,saved))
                            if i==a+30 and not feedback and scope=='seg1':
                                # Restart solely from serialized cash/inventory. A virtual distant end gives a regular close.
                                for leg,(book,ref) in enumerate(zip(books,refs)):
                                    snap=book.snapshot()
                                    shot=dest/f'checkpoint_{core}_{sat}_{leg}.npz'
                                    np.savez(shot,nav=snap[0],cash=snap[1],lots=snap[2],anchor=a,next_day=i+1)
                                    advance,ev=book.step(i+1,b+100)
                                    disk=np.load(shot)
                                    book.restore((float(disk['nav']),disk['cash'],disk['lots']))
                                    restored,again=book.step(i+1,b+100)
                                    np.testing.assert_array_equal(advance,restored)
                                    np.testing.assert_array_equal(ev,again)
                                    np.testing.assert_allclose(advance,ref.iloc[i+1-a][book.fields],atol=1e-10,rtol=0)
                                    # Naive use of today as terminal would unwind the new sleeve.
                                    clock.append(dict(core=core,satellite=sat,leg=leg,date=m.days[i+1],orders=len(ev),restart_error=0.,nav_error=abs(ref.nav.iloc[i+1-a]-advance[0])))
                                    book.restore(snap)
                        if not feedback:
                            fixed=saved;independent_fee=real_fee;ind_end=nav
                        else:
                            sums.append(dict(scope=scope,core=core,satellite=sat,fixed_saved=fixed,fixed_fee_fraction=fixed/independent_fee,
                                feedback_saved=saved,external_fee=real_fee,independent_fee=independent_fee,independent_end=ind_end,
                                combined_end=nav,nav_gain=nav-ind_end))
                            if all_orders:
                                pd.DataFrame(np.vstack(all_orders),columns=['day','leg','phase','stock','uncrossed_external','external','credit']).to_parquet(dest/f'{core}_{sat}_{scope}.parquet',index=False)
            print(scope,flush=True)
    pd.DataFrame(sums).to_csv(dest/'summary.csv',index=False)
    pd.DataFrame(clock).to_csv(dest/'restart_checks.csv',index=False)
    pd.DataFrame(days,columns='scope core satellite feedback date nav cash fee crossed_volume cumulative_saving'.split()).to_parquet(dest/'daily.parquet',index=False)


if __name__=='__main__':
    run()

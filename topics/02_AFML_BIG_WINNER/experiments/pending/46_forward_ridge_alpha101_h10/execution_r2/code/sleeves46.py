"""Derive each sleeve's closing cash and positions from net share changes and actual fees."""
from context46 import *
from account44 import run_book,kernel


def run():
    m=market(False)
    c=pd.read_parquet(E45/'outputs/scores.parquet',columns=['entry_idx','instrument','signal_date','C1'])
    cg=target_grid(m,c,'C1','Top10')
    fn=kernel()
    out=[];blocks=[]
    for rec in pd.read_csv(RESULT/'book_checks.csv',dtype={'scope':str}).itertuples():
        book=RESULT/f'books/{rec.arm}/{rec.fee}'
        daily=pd.read_parquet(book/f'{rec.scope}.parquet')
        tr=pd.read_parquet(book/f'{rec.scope}_orders.parquet')
        h=5 if rec.arm in ['C1','H5_T10','H5_T30'] else 10
        a,b=m.days.get_indexer(daily.index[[0,-1]])
        if rec.arm=='C1':
            v,t,err=run_book(m,fn,cg,(daily.index[0],daily.index[-1],daily.index[-1]),5,FEE[rec.fee])
            np.testing.assert_allclose(v.nav,daily.nav,atol=1e-10,rtol=0)
            t.to_parquet(book/f'{rec.scope}_shares.parquet',compression='zstd',index=False)
        else:t=tr
        jj=t.stock.to_numpy(int);ii=t.day.to_numpy(int)
        stocks=t['units' if 'units' in t else 'new_units'].to_numpy()-t.old_units.to_numpy()
        # Keep each phase small; sparse trade files preserve all identities and share changes.
        sums=np.zeros((len(daily),2))
        for p in range(h):
            use=t.phase==p
            lots=np.zeros((len(daily),m.n))
            np.add.at(lots,(ii[use]-a,jj[use]),stocks[use])
            lots=np.cumsum(lots,axis=0)
            funds=1/h-np.bincount(ii[use]-a,weights=(t.flow+t.fee)[use],minlength=len(daily)).cumsum()
            marks=m.planes[1][a:b+1].copy()
            marks[-1]=m.planes[0][b]
            assert np.isfinite(marks[np.abs(lots)>1e-13]).all()
            invested=(lots*np.nan_to_num(marks)).sum(axis=1)
            sums+=np.column_stack((funds,invested+funds))
            out.append(pd.DataFrame(dict(date=daily.index,phase=p,scope=rec.scope,fee=rec.fee,arm=rec.arm,
                cash=funds,stock_value=invested,nav=invested+funds,positions=(np.abs(lots)>1e-13).sum(axis=1))))
        np.testing.assert_allclose(sums,daily[['cash','nav']],atol=1e-8,rtol=0)
        buy=m.planes[2][ii,jj];sell=m.planes[3][ii,jj]
        blocked=(t.blocked!=0 if 'blocked' in t else (t.sell_blocked!=0 if 'sell_blocked' in t else (t.target>0)&(buy==0)))
        if blocked.any():
            cols=['day','phase','stock','target','flow']
            subset=t.loc[blocked,cols].copy()
            subset['can_buy']=buy[blocked];subset['can_sell']=sell[blocked]
            blocks.append(subset.assign(scope=rec.scope,arm=rec.arm,fee=rec.fee))
    pd.concat(out,ignore_index=True).to_parquet(RESULT/'sleeves_daily.parquet',index=False,compression='zstd')
    if blocks:pd.concat(blocks,ignore_index=True).to_parquet(RESULT/'order_restrictions.parquet',index=False)


if __name__=='__main__':run()

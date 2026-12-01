"""Independent delivery checks using the persisted transactions, not the simulator state."""
from paths47 import *
def run():
    rows=[]
    master=pd.read_parquet(RUN/'sources/ep46_followup_v2/sources/stock_basic.parquet').set_index('instrument')
    for file in sorted((OUT/'books').glob('*/*/*/*/status.json')):
        info=json.loads(file.read_text())
        folder=file.parent
        d=pd.read_parquet(folder/'daily.parquet')
        z=pd.read_parquet(folder/'orders.parquet')
        assert len(d)==info['expected_days']==info['days'] and info['status']=='complete'
        a,b=DAYS.get_indexer(pd.to_datetime(SEG[info['pool']][info['seg']-1]))
        assert d.date.tolist()==DAYS[a:b+1].strftime('%Y-%m-%d').tolist()
        np.testing.assert_array_equal(z.flow_shares,z.flow_shares.round())
        gr=z.groupby(['date','instrument'])
        orders=gr.agg(executed=('external_shares','sum'),reported=('executed_broker_shares','first'),price=('open','first'),commission=('commission','sum'),stamp=('stamp','sum'),transfer=('transfer','sum'),can_buy=('can_buy','first'),can_sell=('can_sell','first')).reset_index()
        np.testing.assert_allclose(orders.executed,orders.reported,rtol=0,atol=1e-8)
        traded=orders[orders.executed.ne(0)].copy();val=traded.executed.abs()*traded.price
        buy=traded.executed>0;star=traded.instrument.map(master.market).eq('科创板')
        assert traded.loc[buy,'can_buy'].all() and traded.loc[~buy,'can_sell'].all()
        assert (traded.executed[buy&star]>=200).all() and (traded.executed[buy&~star]%100==0).all()
        cents=lambda x:np.floor(x*100+.500000001)/100
        np.testing.assert_allclose(traded.commission,np.maximum(5.,cents(val*.0003)),atol=1e-7,rtol=0)
        np.testing.assert_allclose(traded.transfer,cents(val*np.where(traded.date<'2022-04-29',.00002,.00001)),atol=1e-7,rtol=0)
        np.testing.assert_allclose(traded.stamp,cents(val*np.where(buy,0,np.where(traded.date<'2023-08-28',.001,.0005))),atol=1e-7,rtol=0)
        np.testing.assert_allclose(d.fee.sum(),traded[['commission','stamp','transfer']].sum().sum(),rtol=0,atol=1e-6)
        np.testing.assert_allclose(d.filled.sum(),val.sum(),rtol=0,atol=1e-4)
        assert d.cash.min()>=-1e-6
        rows.append((info['pool'],info['arm'],info['capital'],info['seg'],len(d),len(traded),int((traded.commission==5).sum()),d.cash.min()))
    assert len(rows)==28
    p=pd.read_csv(OUT/'paired_statistics.csv')
    for capital in [2000000,5000000,20000000]:
        assert p[(p.pool=='300')&(p.capital==capital)&p.stage.eq('all')].n.eq(67).all()
    assert p[(p.pool=='mid') & p.stage.eq('all')].n.eq(66).all()
    cash=pd.read_csv(OUT/'account_summary.csv')
    assert cash.cash_error.max()<1e-4 and cash.nav_error.max()<1e-5
    pd.DataFrame(rows,columns='pool arm capital segment days external_orders minimum_commissions min_close_cash'.split()).to_csv(OUT/'independent_book_checks.csv',index=False)
    print(json.dumps(dict(segment_books=len(rows),sum_book_days=sum(r[4] for r in rows),external_orders=sum(r[5] for r in rows),max_cash_error_CNY=cash.cash_error.max(),max_nav_error_CNY=cash.nav_error.max())))
if __name__=='__main__':run()

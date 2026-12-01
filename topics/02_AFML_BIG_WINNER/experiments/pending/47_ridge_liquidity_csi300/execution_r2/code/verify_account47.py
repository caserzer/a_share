"""Replay a controlled cash dividend and bonus issue then reconcile the resulting order and NAV path."""
import tempfile
import broker47 as book
from paths47 import *
def run():
    book.tests()
    a=DAYS.get_loc(pd.Timestamp('2021-01-11')); n=10
    class Fixture:pass
    m=Fixture();m.symbols=pd.Index([f'SZ{i:06d}' for i in range(n)])
    m.op=np.full((len(DAYS),n),10.);m.cl=m.op.copy()
    m.buy=np.ones(m.op.shape,bool);m.sell=m.buy.copy();m.star=np.zeros(n,bool)
    m.sourced=set(range(n));m.unresolved=set();m.covered={(a+2,0)};m.factor_jump=np.zeros(m.op.shape,bool)
    m.rights=set();m.conversions={};m.actions={a+2:[(0,a+1,1.,a+4,.2,a+3)]}
    m.op[a+2:,0]=7.5;m.cl[a+2:,0]=7.5
    m.buy[a+1,0]=False
    f=pd.DataFrame([(i,j) for i in range(a,a+13) for j in range(n)],columns=['entry_idx','j'])
    f['instrument']=m.symbols[f.j];f['A']=-f.j
    with tempfile.TemporaryDirectory() as d:
        dest=book.OUT;book.OUT=Path(d)
        try:
            book.SEG['fixture']=[(str(DAYS[a].date()),str(DAYS[a+12].date()))]
            book.replay(m,f,'A',5000000,1,'fixture')
            z=Path(d)/'books/fixture/A/5000000/1'
            daily=pd.read_parquet(z/'daily.parquet');order=pd.read_parquet(z/'orders.parquet');events=pd.read_parquet(z/'actions.parquet')
            num=order.loc[order.day==a,'external_shares'].sum()
            assert num>0 and daily.iloc[2].receivable==num and daily.iloc[4].receivable==0
            assert events.query("event=='listed_shares'").shares.sum()==int(num*.2)
            assert daily.iloc[1].blocked>0 and daily.iloc[1].buy==0
            np.testing.assert_allclose(daily.nav,daily.cash+daily.receivable+daily.stock_value,rtol=0,atol=1e-7)
            np.testing.assert_allclose(daily.nav.iloc[0],5000000-daily.fee.iloc[0],rtol=0,atol=1e-7)
            assert np.max(abs(daily.nav.to_numpy()-(5000000-daily.fee.cumsum())))<1e-6
            assert json.loads((z/'status.json').read_text())['status']=='complete'
        finally: book.OUT=dest;book.SEG.pop('fixture')
if __name__=='__main__':run()

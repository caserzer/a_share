from common import *
from books import windows
from gate import gate_series
from types import SimpleNamespace
import tempfile

COLUMNS='day phase stock old_due due old_units units target flow external fee blocked'.split()

def library():
    source=ROOT/'code/renew.cpp'
    lib=Path('/tmp')/('ep45renew-'+hashlib.sha256(source.read_bytes()).hexdigest()[:16]+'.so')
    if not lib.exists():
        subprocess.run(['g++','-O3','-std=c++17','-shared','-fPIC',str(source),'-o',str(lib)],check=True)
    return ct.CDLL(str(lib))

def run(lib,m,ids,a,b,gate,retention,fees):
    v=np.full((b-a+1,len(FIELDS)),np.nan)
    with tempfile.NamedTemporaryFile() as tmp:
        cut=lib.renew(m.n,a,b,ids.shape[1],ptr(ids),*[ptr(z) for z in m.planes],len(m.planes[-1]),ptr(gate),*map(ct.c_double,[retention,*fees]),ptr(v),tmp.name.encode())
        assert a<cut<=b+1,(cut,a,b)
        trace=pd.read_csv(tmp.name,names=COLUMNS,float_precision='round_trip').query('day<@cut').copy()
    df=pd.DataFrame(v[:cut-a],index=m.days[a:cut].rename('date'),columns=FIELDS)
    # Rebuild the portfolio from signed changes in physical units including conversions.
    changes=np.zeros((cut-a,m.n));di=trace.day.to_numpy(int)-a;stocks=trace.stock.to_numpy(int)
    np.add.at(changes,(di,stocks),trace.units-trace.old_units)
    units=changes.cumsum(axis=0)
    marks=m.planes[1][a:cut].copy()
    if cut==b+1:marks[-1]=m.planes[0][b]
    assert np.isfinite(marks[np.abs(units)>1e-14]).all()
    reconstructed_cash=1-np.bincount(di,weights=trace.flow+trace.fee,minlength=cut-a).cumsum()
    reconstructed_nav=reconstructed_cash+(units*np.nan_to_num(marks)).sum(axis=1)
    error=max(np.abs(df.cash-reconstructed_cash).max(),np.abs(df.nav-reconstructed_nav).max())
    assert error<1e-8,error
    trace['fee_reserve']=np.where(trace.flow>0,trace.flow*fees[0],-trace.flow*fees[1])
    return df,trace,error

def acceptance(lib):
    rows=[]
    for case in ['sell_only_underweight','buy_only_overweight','both_blocked','zero_delta','sell_only_overweight','unselected_blocked','multiple_sleeves_cross','corporate_action','last_open']:
        n=4;days=17;a=1;b=15
        p=np.ones((days,n));buy=np.ones_like(p,dtype='u1');sell=buy.copy();act=np.empty((0,3),'i4')
        ranks=np.full((days,3),-1,'i4');ranks[[1,6],:2]=[0,1]
        if case in ('sell_only_underweight','both_blocked'):p[6:,0]=.8;buy[6,0]=0
        if case in ('buy_only_overweight','sell_only_overweight'):p[6:,0]=1.2
        if case in ('buy_only_overweight','both_blocked'):sell[6,0]=0
        if case=='sell_only_overweight':buy[6,0]=0
        if case in ('unselected_blocked','multiple_sleeves_cross'):
            ranks[6,:2]=[1,2];sell[6,0]=0
            if case=='multiple_sleeves_cross':ranks[7,0]=0
        if case=='corporate_action':
            act=np.array([[0,3,5]],'i4');p[5:,3]=2;ranks[6,:2]=[3,1]
        if case=='last_open':ranks[10,:2]=[0,2];sell[15,0]=0;p[15,0]=2
        m=SimpleNamespace(n=n,days=pd.date_range('2020-01-01',periods=days),planes=(p,p.copy(),buy,sell,act))
        fee=(.001,.002) if case=='multiple_sleeves_cross' else (0.,0.)
        df,tr,err=run(lib,m,ranks,a,b,np.ones(days),.15,fee)
        e=tr.query('day==6 and stock==0')
        if case in ('sell_only_underweight','buy_only_overweight','both_blocked','zero_delta'):
            r=e.iloc[0];assert r.flow==0 and r.due==11 and r.old_units==r.units and r.fee==0
            assert (r.blocked>0 if case in ('both_blocked','sell_only_underweight') else r.blocked<0 if case=='buy_only_overweight' else r.blocked==0)
            assert tr.query('day==7 and phase==0 and stock==0').empty
        if case=='sell_only_overweight':assert e.iloc[0].flow<0 and e.iloc[0].due==11
        if case.startswith('unselected') or case.startswith('multiple'):
            assert e.iloc[0].due==6 and e.iloc[0].blocked<0 and tr.query('day==7 and phase==0 and stock==0').iloc[0].flow<0
        if case=='multiple_sleeves_cross':
            legs=tr.query('day==7 and stock==0')
            assert len(legs)==2 and legs.flow.abs().sum()>abs(legs.external.sum())
            np.testing.assert_allclose(legs.fee.sum(),max(0,legs.flow.sum())*fee[0]+max(0,-legs.flow.sum())*fee[1],atol=1e-12)
        if case=='corporate_action':
            old,new=tr.query('day==5').iloc[:2].itertuples(index=False)
            assert new.stock==3 and old.old_units==2*new.units and old.old_due==new.due and old.flow==new.flow==0
        if case=='last_open':
            r=tr.query('day==15 and stock==0').iloc[0];assert r.due==15 and r.flow==0 and r.units>0
        rows.append(dict(case=case,passed=True,reconstruction_error=err))
    pd.DataFrame(rows).to_csv(OUT/'E_acceptance.csv',index=False)

def main():
    lib=library();acceptance(lib)
    m=market(False);scores=pd.read_parquet(OUT/'scores.parquet');rows=[]
    for arm,key,retention,gated in [('E_ref','state',0,False),('E1','state',.15,False),('ABE_ref','A1',0,True),('ABE1','A1',.15,True)]:
        ids=target_grid(m,scores,key,'Pool')[0];gate=gate_series(m) if gated else np.ones(len(m.days))
        for scheme,fees in FEE.items():
            if scheme not in ('paper','zero','project'):continue
            dest=OUT/'books'/arm/scheme;dest.mkdir(exist_ok=True,parents=True)
            for name,start,end in windows(m):
                a,b=m.days.get_indexer(pd.to_datetime([start,end]))
                df,tr,err=run(lib,m,ids,int(a),int(b),gate,retention,fees)
                df.to_parquet(dest/f'{name}.parquet');tr.to_parquet(dest/f'{name}_orders.parquet',index=False)
                rows.append(dict(arm=arm,fee=scheme,scope=name,error=err,days=len(df),end=df.index[-1],residual_positions=df.positions.iloc[-1]))
        print(arm,flush=True)
    pd.DataFrame(rows).to_csv(OUT/'E_checks.csv',index=False)
if __name__=='__main__':main()

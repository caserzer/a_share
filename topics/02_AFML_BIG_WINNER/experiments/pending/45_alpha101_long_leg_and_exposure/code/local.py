from common import *
from signal_engine import panel
import warnings

def run():
    m=market(False); lib=native()
    f,cols=panel('alpha101','300',5)
    f=f.sort_values(['signal_date','instrument'],ascending=[True,False])
    days=len(m.days)
    grids=np.full((len(cols)*2,days,10),-1,np.int32)
    for e,g in f.groupby('entry_idx'):
        values=g[cols].to_numpy()
        ids=m.symbols.get_indexer(g.instrument)
        assert min(ids)>=0
        for j in range(len(cols)):
            v=values[:,j]; ok=np.isfinite(v)
            if ok.sum()<10 or np.ptp(v[ok])==0: continue
            for side,sign in enumerate([1,-1]):
                grids[2*j+side,e]=ids[ok][np.argsort(-sign*v[ok],kind='stable')[:10]]
    frozen=pd.read_parquet(SRC/'300.parquet')
    extra=[target_grid(m,f,'equal','Pool'),target_grid(m,frozen,'state','Top10')]
    labels=[c+s for c in cols for s in ('_high','_low')]+['equal','state']
    np.savez_compressed(OUT/'local_targets.npz',ids=grids,symbols=m.symbols.to_numpy(str),days=m.days.to_numpy())
    for scheme in ['paper','zero','project']:
        records=[]
        for ids,den in [(g,np.ascontiguousarray((g[:,0]>=0)*10,dtype=np.int32)) for g in grids]+extra:
            result=np.full((days,5),np.nan)
            lib.local_books(m.n,days,ids.shape[1],*[ptr(z) for z in (ids,den,*m.planes)],len(m.planes[-1]),*map(ct.c_double,FEE[scheme]),ptr(result))
            records.append(result)
        arr=np.stack(records,axis=1)
        np.savez_compressed(OUT/f'local_{scheme}.npz',books=arr,legs=labels,entry_dates=m.days.to_numpy())
        print(scheme,flush=True)
if __name__=='__main__':run()

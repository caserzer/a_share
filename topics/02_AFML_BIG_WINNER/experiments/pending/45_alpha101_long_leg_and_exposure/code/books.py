from common import *
from gate import gate_series
from account_summary44 import total_return_indices
from paired44 import stats
import tempfile
import sys

def windows(m):
    out=[(f'seg{i}',s[0],s[1]) for i,s in enumerate(SEG300,1)]
    for year in range(2021,2027):
        days=m.days[(m.days.year==year)&(m.days>='2021-01-11')&(m.days<='2026-10-12')]
        out.append((str(year),days[0],days[-1]))
    return out

def archive_orders(path,d,out):
    names='day phase stock target flow external fee blocked'.split()
    tr=pd.read_csv(path,header=None,names=names)
    if not tr.empty:
        g=tr.groupby('day').agg(fee=('fee','sum'),net=('external','sum'))
        np.testing.assert_allclose(g.fee.sum(),d.fee.sum(),atol=1e-9)
        np.testing.assert_allclose(g.net.sum(),d.buy.sum()-d.sell.sum(),atol=1e-9)
    tr.to_parquet(out,index=False,compression='zstd')

def main():
    m=market(False);lib=native();scores=pd.read_parquet(OUT/'scores.parquet')
    gate=gate_series(m); gate2=np.ones(len(m.days))
    per_entry=scores.groupby('entry_idx').gate_B2.first()
    gate2[per_entry.index]=per_entry
    arms={c:(c,None) for c in scores if c not in ['entry_idx','signal_date','instrument','gate_B2']}
    arms.update(equal=('equal',None),B1=('state',gate),B2=('state',gate2),AB1=('A1',gate),IC_gate=('A1_ref',gate))
    for arm,(key,weights) in arms.items():
        grid=target_grid(m,scores,key,'Pool' if key=='equal' else 'Top10')
        for fee in ['paper','zero','project']:
            dest=OUT/'books'/arm/fee
            dest.mkdir(exist_ok=True,parents=True)
            for name,start,end in windows(m):
                daily=dest/f'{name}.parquet'
                if daily.exists():continue
                with tempfile.NamedTemporaryFile() as order:
                    d=replay(lib,m,grid,start,end,FEE[fee],weights,order=order.name)
                    archive_orders(order.name,d,dest/f'{name}_orders.parquet')
                d.to_parquet(daily)
        print(arm,flush=True)
if __name__=='__main__':main()

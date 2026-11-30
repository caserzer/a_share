from pathlib import Path
import sys, subprocess, ctypes as ct, hashlib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
EP = next(ROOT.parent.glob('44_*'))
sys.path.insert(0,str(EP/'code'))
from account44 import market,target_grid,FEE,SEG300,FIELDS
from core42 import monthly
OUT = ROOT/'outputs'
SRC = EP/'outputs/signals/alpha101/h5'

def native():
    source = (next(ROOT.parent.glob('42_*'))/'state/weighted.cpp').read_text()
    source = source.replace('p<10','p<5').replace('(i-start)%10','(i-start)%5').replace('i+10','i+5').replace('phase<0 ? .1','phase<0 ? .2')
    source = source.replace('weights?weights[size_t(i)*width+k]:1./denom[i]', '1./denom[i]').replace('budget*weight(k);','budget*weight(k)*(weights?weights[i]:1.0);').replace('planned+=budget*requested','planned+=budget*requested*(weights?weights[i]:1.0)').replace('unfilled+=budget*(requested-frac)','unfilled+=budget*(requested-frac)*(weights?weights[i]:1.0)')
    source += (ROOT/'code/local.inc').read_text()
    path = Path('/tmp')/('ep45-'+hashlib.sha256(source.encode()).hexdigest()[:20])
    lib = path.with_suffix('.so')
    if not lib.exists():
        path.with_suffix('.cpp').write_text(source)
        subprocess.run(['g++','-shared','-fPIC','-O3',str(path.with_suffix('.cpp')),'-o',str(lib)],check=True)
    return ct.CDLL(str(lib))

def ptr(a):
    return ct.c_void_p(a.ctypes.data)

def replay(lib,m,grid,first,last,fee,gate=None,trace=None,order=None):
    a,b=m.days.get_indexer([pd.Timestamp(first),pd.Timestamp(last)])
    ids,den=grid
    v=np.full((b-a+1,len(FIELDS)),np.nan)
    cut=lib.replay(m.n,int(a),int(b),int(b),ids.shape[1],*[ptr(z) for z in (ids,den,*m.planes)],len(m.planes[-1]),-1,1,*map(ct.c_double,fee),ptr(v),str(order).encode() if order else b'',ptr(gate) if gate is not None else None,str(trace).encode() if trace else b'')
    assert a<cut<=b+1
    return pd.DataFrame(v[:cut-a],index=m.days[a:cut].rename('date'),columns=FIELDS)

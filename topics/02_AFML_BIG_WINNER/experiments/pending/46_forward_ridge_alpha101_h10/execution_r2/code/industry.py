"""I1 pairs cash-matched portfolios and uses only preceding-close covariates."""
import ctypes as ct
import subprocess
import tempfile
import sector46
from pathlib import Path
from context46 import E42, RESULT, np, pd
from basket import basket
from core42 import FIELDS, monthly
import sys
sys.path.insert(0, str(E42 / "events/industry_rebalance"))
from replay import schedule
from engine import RANGES


def sampled(date, top, cand, mask):
    seeds = np.arange(4601, 4701, dtype=np.uint64)[:, None]
    free = np.ones((100, len(cand)), bool)
    picks = np.full((100,len(top)), -1, np.int32)
    for j, target in enumerate(top):
        if not len(cand):
            continue
        valid = free & mask[j]
        x = np.uint64(date * 1000003 + int(target)) + seeds * np.uint64(1009) + cand.astype(np.uint64)
        with np.errstate(over="ignore"):
            x += np.uint64(0x9E3779B97F4A7C15)
            x = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
            x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
            x ^= x >> np.uint64(31)
        rows = np.flatnonzero(valid.any(axis=1))
        idx = np.where(valid, x, np.iinfo(np.uint64).max).argmin(axis=1)[rows]
        free[rows,idx] = False
        picks[rows,j] = cand[idx]
    return picks


def build():
    s, ops, targets, eligible, w, known = basket()
    m = s.m
    annual='--annual' in sys.argv
    dest = RESULT / ('industry_annual' if annual else 'industry')
    dest.mkdir(exist_ok=True)
    n = len(m.days)
    kmax = int(ops["head"].max())
    max_basket = int(ops.covered.max())
    orig = np.full((n,kmax), -1, "i4")
    peers = np.full((100,n,kmax), -1, "i4")
    matched = np.full_like(peers,-1)
    broad = np.full((n,max_basket), -1, "i4")
    weights = np.zeros(broad.shape)
    k = np.zeros(n, "i4")
    for e, g in ops.iterrows():
        i = e-1
        sector = s.sector(i)
        pool = s.pool[e]
        allowed = eligible[i] & w[i-1] & w[i-6] & np.isfinite(s.cap[e]) & (sector!="未知")
        ids = pool[allowed[pool]] if known[i] else np.array([],int)
        assert len(ids)==g.covered
        top = np.array(targets.get(e,[]), int)
        k[e] = len(top)
        orig[e,:len(top)] = top
        if not len(top):
            continue
        cand = np.setdiff1d(ids,top)
        mask = sector[top,None] == sector[cand]
        for raw in [s.cap[e],s.adv[i]]:
            rank = np.full(m.n,np.nan)
            rank[pool] = pd.Series(raw[pool]).rank(pct=True)
            mask &= np.abs(rank[top,None]-rank[cand]) <= .1
        chosen = sampled(int(m.days[i].strftime("%Y%m%d")),top,cand,mask)
        for seed, row in enumerate(chosen):
            obs = row >= 0
            peers[seed,e,:obs.sum()] = row[obs]
            matched[seed,e,:obs.sum()] = top[obs]
        j = 0
        for sec in np.unique(sector[top]):
            group = ids[sector[ids]==sec]
            end = j+len(group)
            broad[e,j:end] = group
            weights[e,j:end] = (sector[top]==sec).mean() / len(group)
            j=end
        assert abs(weights[e].sum()-1)<1e-12
    np.savez_compressed(dest/'plans.npz',original=orig,peers=peers,matched=matched,broad=broad,weights=weights,denom=k)
    native = (E42/'state/weighted.cpp').read_text()
    native = native.replace('const char *tracefile) {','const char *tracefile, const int *calendar) {')
    native = native.replace('int active=(i-start)%10;', 'int active=calendar?0:(i-start)%10; int due=calendar?calendar[i]:i+10;')
    native = native.replace('i+10<=end','due>i && due<=end').replace('allocation/price[j],i+10','allocation/price[j],due')
    legacy = pd.read_csv(E42/'events/industry_rebalance/daily.csv',parse_dates=['date'])
    native=sector46.instrument(native)
    labels=pd.DataFrame([s.sector(max(0,i-1)) for i in range(n)])
    sectors,codes=np.unique(labels.to_numpy().ravel(),return_inverse=True)
    codes=np.ascontiguousarray(codes.reshape(n,m.n),dtype='i4')
    del labels
    md, daily, stops, exposures = [],[],[],[]
    with tempfile.TemporaryDirectory() as tmp:
        cpp=Path(tmp)/'industry.cpp'
        cpp.write_text(native)
        lib=cpp.with_suffix('.so')
        subprocess.run(['g++','-O3','-std=c++17','-shared','-fPIC',str(cpp),'-o',str(lib)],check=True)
        fn=ct.CDLL(str(lib)).replay
        fn.argtypes=[ct.c_int]*5+[ct.c_void_p]*7+[ct.c_int]*3+[ct.c_double]*2+[ct.c_void_p,ct.c_char_p,ct.c_void_p,ct.c_char_p,ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_void_p]
        spans=list(enumerate(RANGES,1))
        if annual:
            spans=[]
            for year in range(2021,2027):
                d=m.days[(m.days.year==year)&(m.days>='2021-01-11')&(m.days<='2026-10-12')]
                if year==2023:
                    spans.extend([('2023a',(d[0],d[-1],pd.Timestamp('2023-06-15'))),
                                  ('2023b',(pd.Timestamp('2023-06-19'),d[-1],d[-1]))])
                else:
                    spans.append((str(year),(d[0],d[-1],d[-1])))
        for stage,span in spans:
            a,b,stop=m.days.get_indexer(pd.to_datetime(span))
            for cal in ['sleeves','month']:
                due=schedule(m.days,a,True) if cal=='month' else None
                arms=[('original',-1,orig,None),('equal',-1,broad,weights)]
                for seed in range(100):
                    arms += [('matched_original',seed+4601,matched[seed],None),('peer',seed+4601,peers[seed],None)]
                for arm,seed,ids,ws in arms:
                    out=np.full((stop-a+1,len(FIELDS)),np.nan)
                    sector_values=np.zeros((len(out),len(sectors),4))
                    cut=fn(m.n,a,b,stop,ids.shape[1],*[x.ctypes.data for x in (ids,k,*m.planes)],len(m.planes[-1]),
                        -1 if due is None else 0,1,.001,.002,out.ctypes.data,b'',None if ws is None else ws.ctypes.data,b'',None if due is None else due.ctypes.data,codes.ctypes.data,len(sectors),sector_values.ctypes.data)
                    assert a<cut<=stop+1
                    df=pd.DataFrame(out[:cut-a],index=m.days[a:cut].rename('date'),columns=FIELDS)
                    if arm=='original' and not annual:
                        name='原十袖错峰' if due is None else '每自然月整仓'
                        ref=legacy[(legacy.stage==stage)&(legacy.strategy==name)].set_index('date')
                        assert df.index.equals(ref.index)
                        np.testing.assert_allclose(df.nav,ref.nav,atol=1e-9,rtol=0)
                    strict=df.iloc[:-1] if cut==b+1 else df
                    tag=dict(stage=stage,calendar=cal,arm=arm,seed=seed)
                    exposures.append(sector46.summarize(df,sector_values[:len(df)],sectors,tag))
                    md.append(monthly(strict,m.days).reset_index().assign(**tag))
                    daily.append(df.reset_index().assign(**tag))
                    stops.append(dict(**tag,days=len(df),last=df.index[-1],scheduled=m.days[stop],net=df.nav.iloc[-1]-1))
                print(stage,cal,flush=True)
    pd.concat(exposures,ignore_index=True).to_parquet(dest/'sector_attribution.parquet',index=False)
    pd.concat(md,ignore_index=True).to_parquet(dest/'months.parquet')
    pd.concat(daily,ignore_index=True).to_parquet(dest/'daily.parquet',compression='zstd')
    pd.DataFrame(stops).to_csv(dest/'coverage.csv',index=False)


if __name__=='__main__':
    build()

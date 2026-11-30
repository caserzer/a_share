"""Replay the EP41/42 netted account with the registered holding term and fee pair."""
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
EP42 = next(ROOT.parent.glob('42_*'))
EP43 = next(ROOT.parent.glob('43_*'))
sys.path.insert(0, str(EP42 / 'state'))
from core42 import FIELDS, SEG300, SEG800, market
OUT = ROOT / 'outputs'
SUMMARY = OUT / 'account_summary'
FEE = {'project': (.001, .002), 'double': (.002, .004), 'zero': (0., 0.), 'paper': (.001, .001)}
ARMS = ['static', 'rolling', 'state', 'random', 'fixed_all', 'full']
TRACE = np.dtype([(k, 'i4') for k in ['day', 'phase', 'stock']] + [(k, 'f8') for k in
                 ['old_units', 'new_units', 'flow', 'external', 'fee', 'target', 'sell_blocked']])

def substitute(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f'Unexpected upstream book code: {old}')
    return source.replace(old, new)

def kernel():
    """Only change sleeve term, capital split and logging; preserve upstream accounting."""
    source = (EP42 / 'state/weighted.cpp').read_text()
    source = source.replace('extern "C" int replay', """
    static int missing_stock = -1, missing_mark = 0;
    extern "C" int missing_stock44(){return missing_stock;}
    extern "C" int missing_mark44(){return missing_mark;}
    extern "C" int replay""")
    source = substitute(source,'double lastnav=1;', 'missing_stock=-1; missing_mark=0; double lastnav=1;')
    source = substitute(source,'if(!std::isfinite(amount)){until=i;', 'if(!std::isfinite(amount)){missing_stock=j;missing_mark=1;until=i;')
    source = substitute(source,'if(!std::isfinite(value)){until=i;', 'if(!std::isfinite(value)){missing_stock=h.first;missing_mark=(i==end?1:2);until=i;')
    source = substitute(source, 'int n, int start', 'int hold, int n, int start')
    source = source.replace('p<10;', 'p<hold;').replace('(i-start)%10', '(i-start)%hold').replace('i+10', 'i+hold')
    source = substitute(source, 'phase<0 ? .1', 'phase<0 ? 1.0/hold')
    snapshot = 'if(trace)for(const auto &h:lots[p])prior[p][h.first]=h.second.units;'
    source = substitute(source, snapshot, '')
    source = substitute(source, 'if(!expired && !decision)continue;', 'if(!expired && !decision)continue;\n' + snapshot)
    source = substitute(source, 'if(trace){\n                    std::map<int,double> after;',
                        'if(trace && (!prior[p].empty() || !wanted[p].empty() || !flow[p].empty())){\n                    std::map<int,double> after;')
    old = source[source.index('double terms[]={'):source.index('std::fwrite(key')]
    source = substitute(source, old, '''double f=flow[p][j], target=wanted[p][j], block=blocked[p][j];
                        if(old==now && f==0 && target==0 && block==0)continue;
                        double b=buyers[j],s=sellers[j],x=std::min(b,s);
                        double external=f>0?f*(1-x/b):(s?f*(1-x/s):0);
                        double terms[]={old,now,f,external,paid[p][j],target,block};
                        ''')
    digest = hashlib.sha256(source.encode()).hexdigest()[:20]
    dest = Path(tempfile.gettempdir()) / f'ep44-book-{digest}.so'
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            cpp = Path(tmp) / 'book.cpp'
            cpp.write_text(source)
            lib = cpp.with_suffix('.so')
            subprocess.run(['g++', '-O3', '-std=c++17', '-fPIC','-shared', str(cpp), '-o', str(lib)], check=True)
            os.replace(lib, dest)
    lib = ct.CDLL(str(dest))
    fn = lib.replay
    fn.source_digest = hashlib.sha256(source.encode()).hexdigest()
    fn.missing_stock = lib.missing_stock44
    fn.missing_mark = lib.missing_mark44
    fn.argtypes = [ct.c_int]*6+[ct.c_void_p]*7+[ct.c_int]*3+[ct.c_double]*2+[ct.c_void_p,ct.c_char_p,ct.c_void_p,ct.c_char_p]
    return fn

def target_grid(m, df, arm, seats):
    # Reproduce EP43 instrument-descending tie handling. The membership/qualification
    # of the scored population is independent of the availability of future returns.
    keys = ['entry_idx', 'instrument']
    if arm != 'equal':
        keys.insert(1, arm)
        assert np.isfinite(df[arm]).all()
    a = df.sort_values(keys, ascending=[True] + [False]*(len(keys)-1))
    group = a.groupby('entry_idx', sort=False)
    counts = group.size()
    k = counts if seats == 'Pool' else (np.minimum(counts,10) if seats == 'Top10' else counts//10)
    assert k.min() >= 1
    ranks = group.cumcount().to_numpy()
    rows = a.entry_idx.to_numpy()
    keep = ranks < k.loc[rows].to_numpy()
    ids = m.symbols.get_indexer(a.instrument[keep])
    assert ids.min() >= 0 and m.members[rows[keep]-1,ids].all()
    target = np.full((len(m.days), int(k.max())), -1, np.int32)
    target[rows[keep],ranks[keep]] = ids
    denom = np.zeros(len(m.days), np.int32)
    denom[k.index] = k
    return target, denom

def run_book(m, fn, grid, span, hold, fees):
    start,end,stop = m.days.get_indexer(pd.to_datetime(span))
    assert min(start,end,stop)>0 and start<=stop<=end and hold in (5,10)
    ids,denom = grid
    values = np.full((stop-start+1,len(FIELDS)), np.nan)
    with tempfile.NamedTemporaryFile() as tr:
        cut = fn(hold,m.n,start,end,stop,ids.shape[1],*[a.ctypes.data for a in (ids,denom,*m.planes)],
                 len(m.planes[-1]),-1,1,*fees,values.ctypes.data,b'',None,tr.name.encode())
        assert start < cut <= stop+1, (cut,span)
        trace = pd.DataFrame(np.fromfile(tr.name,dtype=TRACE))
    daily = pd.DataFrame(values[:cut-start],columns=FIELDS,index=m.days[start:cut].rename('date'))
    trace = trace.loc[trace.day < cut].copy()
    assert np.isfinite(daily.to_numpy()).all()
    offsets = trace.day.to_numpy()-start
    cash = np.zeros((len(daily),hold))
    np.add.at(cash,(offsets,trace.phase),trace.flow+trace.fee)
    cash = 1./hold - cash.cumsum(axis=0)
    reconstructed = np.column_stack([np.bincount(offsets,weights=v,minlength=len(daily)) for v in
                                     (trace.fee, trace.external.clip(lower=0), -trace.external.clip(upper=0))])
    error = max(np.abs(cash.sum(axis=1)-daily.cash).max(), np.abs(reconstructed-daily[['fee','buy','sell']]).to_numpy().max())
    stocks, codes = np.unique(trace.stock, return_inverse=True)
    units = np.zeros((len(daily),len(stocks)))
    np.add.at(units,(offsets,codes),trace.new_units-trace.old_units)
    units = units.cumsum(axis=0)
    marks = m.planes[1][start:cut,stocks].copy()
    if start<=end<cut:
        marks[end-start] = m.planes[0][end,stocks]
    assert not ((abs(units)>1e-11)&~np.isfinite(marks)).any()
    nav = cash.sum(axis=1) + (units*np.nan_to_num(marks)).sum(axis=1)
    error = max(error, np.abs(nav-daily.nav).max())
    assert error < 1e-8 and cash.min() > -1e-8, (error,cash.min())
    assert np.max(np.abs(daily.fee - fees[0]*daily.buy-fees[1]*daily.sell)) < 1e-9
    daily = daily.join(pd.DataFrame(cash,index=daily.index,columns=[f'cash_{i}' for i in range(hold)]))
    if cut<=stop:
        issuer=fn.missing_stock()
        assert issuer>=0 and fn.missing_mark() in (1,2)
        daily.attrs.update(missing_instrument=m.symbols[issuer],missing_mark=['','open','close'][fn.missing_mark()])
    return daily, trace, error

def market_receipt(m,pool):
    files=[('compiler_source',EP42/'state/weighted.cpp'),('market_loader',EP42/'state/core42.py')]
    record={k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in files}
    for k,a in zip(['open_marks','close_marks','buy','sell','actions'],m.planes):
        record[k]=hashlib.sha256(np.ascontiguousarray(a).view('u1')).hexdigest()
    record['calendar']=hashlib.sha256(m.days.values.tobytes()).hexdigest()
    record['symbols']=hashlib.sha256('\n'.join(m.symbols).encode()).hexdigest()
    record['members']=hashlib.sha256(np.ascontiguousarray(m.members).view('u1')).hexdigest()
    SUMMARY.mkdir(exist_ok=True,parents=True)
    path=SUMMARY/f'market_{pool}.json'
    data=json.dumps(record,indent=2)+'\n'
    if path.exists():
        assert path.read_text()==data
    else:
        path.write_text(data)

def replay_history(pool):
    m = market(pool != '300')
    market_receipt(m,pool)
    fn = kernel()
    suffix = 'scores.parquet' if pool=='300' else 'wide_scores.parquet'
    src = EP42/'state/results'/suffix
    col = 'R' if pool=='300' else 'refit_R'
    scores = pd.read_parquet(src,columns=['entry_idx','signal_date','instrument',col])
    grid = target_grid(m,scores,col,'D10')
    dest = EP43/f'outputs/accounts/{pool}/W/R'
    rows=[]
    for seg,span in enumerate(SEG300 if pool=='300' else SEG800,1):
        d,t,_ = run_book(m,fn,grid,span,10,FEE['project'])
        ref = pd.read_parquet(dest/'daily.parquet',filters=[('multiple','=',1),('segment','=',seg)]).set_index('date')
        assert ref.index.equals(d.index)
        for col in ['nav','cash','fee','crossed','buy','sell','blocked_budget']:
            rows.append((pool,seg,col,len(d),float(np.max(np.abs(ref[col]-d[col])))))
        ref = pd.read_parquet(dest/str(seg)/'targets.parquet').sort_values(['day','phase','stock'])
        begin,end,stop = m.days.get_indexer(pd.to_datetime(span))
        keys=[]
        for e in range(begin,min(end-10,m.days.get_loc(d.index[-1]))+1):
            ids=grid[0][e, :grid[1][e]]
            keys.extend((e,(e-begin)%10,j,1./grid[1][e]) for j in ids)
        reconstructed=pd.DataFrame(keys,columns=ref.columns).sort_values(['day','phase','stock'])
        assert np.array_equal(ref[['day','phase','stock']].to_numpy(),reconstructed[['day','phase','stock']].to_numpy())
        rows.append((pool,seg,'target_weights',len(ref),np.max(abs(ref.target_weight.to_numpy()-reconstructed.target_weight.to_numpy()))))
        ref=pd.read_parquet(dest/str(seg)/'transactions.parquet')
        cols=['day','phase','stock','old_units','new_units','flow','target','fee']
        t=t[(t.target!=0)|(t.flow!=0)|(t.old_units!=t.new_units)|(t.fee!=0)]
        ref=ref[cols].sort_values(cols[:3]);t=t[cols].sort_values(cols[:3])
        assert np.array_equal(ref[cols[:3]].to_numpy(),t[cols[:3]].to_numpy())
        rows.append((pool,seg,'trade_ledger',len(t),np.abs(ref[cols[3:]].to_numpy()-t[cols[3:]].to_numpy()).max()))
    tab=pd.DataFrame(rows,columns=['pool','segment','field','rows','max_abs_error'])
    assert tab.max_abs_error.max()<1e-8
    SUMMARY.mkdir(exist_ok=True,parents=True)
    tab.to_csv(SUMMARY/f'ep43_parity_{pool}.csv',index=False)

def run(family,pool,signal_h):
    m=market(pool!='300')
    fn=kernel()
    market_receipt(m,'300' if pool=='300' else '800')
    source=OUT/f'signals/{family}/h{signal_h}/{pool}.parquet'
    with source.open('rb') as f:
        source_digest=hashlib.file_digest(f,'sha256').hexdigest()
        f.seek(0)
        df=pd.read_parquet(f,columns=['signal_date','instrument','entry_idx']+ARMS)
    assert not df.duplicated(['entry_idx','instrument']).any()
    assert np.array_equal(pd.to_datetime(df.signal_date).to_numpy(),m.days.to_numpy()[df.entry_idx-1])
    pd.Series(m.symbols,name='instrument').to_csv(SUMMARY/f'symbols_{pool}.csv',index_label='stock')
    pd.Series(m.days,name='date').to_csv(SUMMARY/f'calendar_{pool}.csv',index_label='day')
    native = list(enumerate(SEG300 if pool=='300' else SEG800,1))
    for hold in ([5,10] if signal_h==10 else [5]):
        configurations = [('Top10',ARMS),('D10',ARMS),('Pool',['equal'])] if signal_h==10 else [('Top10',ARMS),('Pool',['equal'])]
        for seats,arms in configurations:
            for arm in arms:
                grid=target_grid(m,df,arm,seats)
                h=hashlib.sha256()
                for arr in grid:
                    h.update(arr.view('u1'))
                grid_digest=h.hexdigest()
                path=OUT/f'accounts/{family}/{pool}/h{signal_h}/H{hold}/{seats}/{arm}'
                path.mkdir(exist_ok=True,parents=True)
                rates=['project','zero','double'] if signal_h==10 else ['paper','project','zero','double']
                for scheme in rates:
                    dest=path/scheme
                    dest.mkdir(exist_ok=True)
                    marker=dest/'complete.csv'
                    existing=marker.exists()
                    spans=native.copy()
                    if family=='alpha101' and signal_h==5:
                        ydays=m.days[m.days.year==2025];spans.append((2025,(ydays[0],ydays[-1],ydays[-1])))
                    run_spec=dict(family=family,pool=pool,signal_h=signal_h,hold=hold,seats=seats,arm=arm,
                                  fees=FEE[scheme],spans=spans,signal_sha256=source_digest,
                                  targets_sha256=grid_digest,kernel_sha256=fn.source_digest)
                    signature=hashlib.sha256(json.dumps(run_spec,sort_keys=True,default=str).encode()).hexdigest()
                    if existing:
                        previous=pd.read_csv(marker)
                        if 'signature' in previous:
                            if not previous.signature.eq(signature).all():
                                raise ValueError(f'Existing account input differs; preserve the prior revision: {dest}')
                            continue
                    receipts=[]
                    for seg,span in spans:
                        d,t,error=run_book(m,fn,grid,span,hold,FEE[scheme])
                        if existing:
                            pd.testing.assert_frame_equal(d,pd.read_parquet(dest/f'daily_{seg}.parquet'),check_exact=True)
                            pd.testing.assert_frame_equal(t.reset_index(drop=True),pd.read_parquet(dest/f'trades_{seg}.parquet'),check_exact=True)
                        else:
                            d.to_parquet(dest/f'daily_{seg}.parquet')
                            t.to_parquet(dest/f'trades_{seg}.parquet',index=False,compression='zstd')
                        stop=pd.Timestamp(span[-1]); first_missing=m.days[m.days.get_loc(d.index[-1])+1] if d.index[-1]<stop else pd.NaT
                        receipts.append(dict(segment=seg,start=d.index[0],end=d.index[-1],scheduled_stop=stop,
                                             first_missing_valuation=first_missing,missing_instrument=d.attrs.get('missing_instrument'),
                                             missing_mark=d.attrs.get('missing_mark'),days=len(d),trades=len(t),ledger_error=error,
                                             signal_sha256=source_digest,targets_sha256=grid_digest,
                                             kernel_sha256=fn.source_digest,signature=signature))
                    tmp=marker.with_suffix('.partial')
                    pd.DataFrame(receipts).to_csv(tmp,index=False)
                    tmp.replace(marker)
                print(family,pool,signal_h,hold,seats,arm,flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('command',choices=['audit','run']);p.add_argument('pool',choices=['300','800','800ex300'])
    p.add_argument('--family',choices=['r78','alpha101']);p.add_argument('--signal-h',type=int,choices=[5,10])
    args=p.parse_args()
    if args.command=='audit':
        replay_history(args.pool)
    else:
        run(args.family,args.pool,args.signal_h)

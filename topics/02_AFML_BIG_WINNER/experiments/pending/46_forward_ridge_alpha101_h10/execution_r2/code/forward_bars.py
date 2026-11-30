"""Acquire source-compatible BaoStock bars and Sina divisor histories before entry."""
from pathlib import Path
import sys
import socket
import gzip
import hashlib
import json
from datetime import datetime, timezone
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import requests
import pandas as pd
import time
from live_inputs import RUN
sys.path.insert(0,str(Path.home()/'.cache/a_share/ep30_d2/backfill_v2/vendor'))
import baostock as bs


def bars(chunk):
    root,signal,symbols=chunk
    rec=[]
    socket.setdefaulttimeout(18)
    try:
        login=bs.login()
        if login.error_code!='0':raise RuntimeError(login.error_msg)
        for sym in symbols:
            p=root/(sym+'.csv.gz')
            if not p.exists():
                q=bs.query_history_k_data_plus(sym[:2].lower()+'.'+sym[2:],
                    'date,code,open,high,low,close,volume,amount,turn,tradestatus,isST,adjustflag',
                    start_date='2025-07-01',end_date=signal,frequency='d',adjustflag='3')
                if q.error_code!='0':
                    rec.append(dict(stock=sym,error=q.error_msg));continue
                df=q.get_data()
                if df.empty:
                    rec.append(dict(stock=sym,error='empty bars'));continue
                p.write_bytes(gzip.compress(df.to_csv(index=False).encode(),mtime=0))
            rec.append(dict(stock=sym,bars_sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    except Exception as exc:
        rec.append(dict(error=repr(exc)))
    finally:
        try:bs.logout()
        except Exception:pass
    return rec


def factors(job):
    root,sym=job
    url=f'https://finance.sina.com.cn/realstock/company/{sym.lower()}/qfq.js'
    path=root/(sym+'.js.gz')
    try:
        if not path.exists():
            for attempt in range(3):
                try:
                    resp=requests.get(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn/'},timeout=18)
                    resp.raise_for_status()
                    if ('var '+sym.lower()+'qfq=').encode() not in resp.content:raise ValueError('unexpected factor body')
                    path.write_bytes(gzip.compress(resp.content,mtime=0));break
                except (ValueError,requests.RequestException):
                    if attempt==2:raise
                    time.sleep(1+attempt)
        return dict(stock=sym,url=url,factor_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    except Exception as exc:
        return dict(stock=sym,url=url,error=repr(exc))


def run(signal):
    base=RUN/'forward/input_checks'/signal
    root=base/'bars';root.mkdir(exist_ok=True)
    syms=sorted({s.replace('.','').upper() for p in (base/'membership').glob('*.csv') for s in pd.read_csv(p).code})
    assert len(syms)>=300
    with ProcessPoolExecutor(1) as b, ThreadPoolExecutor(5) as f:
        jobs=[b.submit(bars,(root,signal,syms))]
        frc=list(f.map(factors,[(root,s) for s in syms]))
        bar=[x for future in jobs for x in future.result()]
    rec=dict(signal=signal,observed=datetime.now(timezone.utc).isoformat(),bars=bar,factors=frc)
    (root/'receipt.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1))
    print('bar receipts',len(bar),'bar errors',sum('error' in r for r in bar),'factor errors',sum('error' in r for r in frc))


if __name__=='__main__':
    run(sys.argv[1])

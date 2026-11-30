"""Probe actual latest CSI300 input availability without treating a later fetch as an earlier receipt."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import gzip
from concurrent.futures import ThreadPoolExecutor
import requests
from dotenv import dotenv_values
import pandas as pd
import argparse

ROOT=Path(__file__).resolve().parents[7]
RUN=Path(__file__).resolve().parents[1]


def run(signal):
    dest=RUN/'forward'/'input_checks'/signal
    dest.mkdir(parents=True,exist_ok=True)
    token=dotenv_values(ROOT/'topics/01_askhare_qlib/.env').get('TUSHARE_TOKEN')
    day=signal.replace('-','')
    specs=[('daily',dict(trade_date=day),'ts_code,trade_date,open,high,low,close,vol,amount'),
           ('daily_basic',dict(trade_date=day),'ts_code,trade_date,turnover_rate,free_share'),
           ('adj_factor',dict(trade_date=day),'ts_code,trade_date,adj_factor'),
           ('index_daily',dict(ts_code='000300.SH',start_date=day,end_date=day),'ts_code,trade_date,close'),
           ('index_weight',dict(index_code='000300.SH',start_date=day,end_date=day),'index_code,con_code,trade_date,weight'),
           ('trade_cal',dict(exchange='SSE',start_date=day,end_date=(pd.Timestamp(signal)+pd.Timedelta(days=14)).strftime('%Y%m%d')),'exchange,cal_date,is_open')]
    def fetch(spec):
        api,params,fields=spec
        rec=dict(api=api,params=params,at=datetime.now(timezone.utc).isoformat())
        try:
            if not token:raise ValueError('project provider credential unavailable')
            r=requests.post('https://api.tushare.pro',json=dict(api_name=api,params=params,fields=fields,token=token),timeout=20)
            r.raise_for_status()
            j=r.json()
            rec.update(code=j.get('code'),rows=len((j.get('data') or {}).get('items') or []))
            sha=hashlib.sha256(r.content).hexdigest()
            name=f'{api}-{sha}.json.gz'
            (dest/name).write_bytes(gzip.compress(r.content,mtime=0))
            rec.update(source=name,sha256=sha)
        except (ValueError,requests.RequestException) as exc:
            rec.update(error=type(exc).__name__)
        return rec
    with ThreadPoolExecutor(3) as pool:
        rec=list(pool.map(fetch,specs))
    path=dest/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    path.write_text(json.dumps(rec,indent=2))
    print([(r['api'],r.get('code'),r.get('rows'),r.get('error')) for r in rec])


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('signal')
    run(p.parse_args().signal)

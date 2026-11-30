"""Inventory the price, membership, qualification and benchmark vintages actually on disk."""
import hashlib
import json
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
P = ROOT.parent
D = next(P.glob('36_*/private'))
W = Path.home() / '.cache/a_share/ep38_three_track/market'
S = next(P.glob('38_*/three_track/results'))
OUT = ROOT / 'outputs/sources'

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def main():
    OUT.mkdir(exist_ok=True,parents=True)
    paths = []
    calendar = pd.read_parquet(D/'market.parquet').index

    def extent(path):
        if path.suffix=='.parquet':
            obj=pq.ParquetFile(path)
            columns=obj.schema.names
            rows=obj.metadata.num_rows
            field=next((k for k in ['signal_date','date','trade_date','day'] if k in columns),None)
            if field is None:
                return dict(rows=rows)
            series=obj.read(columns=[field]).column(field).to_pandas()
        elif path.name=='H00300.CSI.json':
            source=json.loads(path.read_text())['data']
            tab=pd.DataFrame(source['items'],columns=source['fields'])
            field,series,rows='trade_date',tab.trade_date,len(tab)
        elif path.name in ('effective_changes.csv','official_notices.csv'):
            tab=pd.read_csv(path)
            field='effective' if 'effective' in tab else 'published'
            series,rows=tab[field],len(tab)
        else:
            return {}
        if field=='day':
            dates=pd.Series(calendar[series.to_numpy()])
        elif field=='trade_date':
            dates=pd.to_datetime(series.astype(str),format='%Y%m%d')
        else:
            dates=pd.to_datetime(series,utc=True)
        return dict(rows=rows,date_field=field,first_record_date=dates.min().date(),
                    last_record_date=dates.max().date())

    def add(pool, path, clock, kind):
        paths.append(dict(pool=pool, path=str(path), bytes=path.stat().st_size, sha256=sha(path),
                          earliest_use=clock, evidence=kind, **extent(path)))
    for pool,base in [('300',D),('800',W)]:
        fields=['qfq_open','qfq_close','qfq_high','qfq_low','open','close','money','volume','turnover_rate',
                'opening_trade_status_v2','limits/daily','suspensions/daily','vendor_trade_status']
        for f in fields:
            if f in ('open','qfq_open'):
                clock='realized opening observation; usable by same-day close; forward open is only for execution, matured label or evaluation'
            elif f in ('vendor_trade_status','suspensions/daily','limits/daily','opening_trade_status_v2'):
                clock='execution only; signal ranking does not inspect the following open'
            else:
                clock='after the recorded session close; historical snapshot'
            add(pool,base/(f+'.parquet'),clock,'retrospective vendor/exchange daily archive')
    for f in ('high','low','market','daily_members'):
        add('300',D/(f+'.parquet'),'current effective session; post-close signals','historical daily panel')
    add('300',D/'members/weekly.parquet','provider updateDate carried forward','historical membership, first publication time unverified')
    for p in ('effective800.parquet','effective_changes.csv','official_notices.csv','official_anchor.json'):
        add('800',S/p,'effective membership date','reconstructed historical membership with notice/anchor checks')
    for pool,path in [('300',D/'net_excess_20261116/H00300.CSI.json'),('800',S/'index800.parquet')]:
        add(pool,path,'close-to-close benchmark only','historical total-return index')
    add('all',next(P.glob('36_*/outputs/manifests/data_snapshot.json')),'input lineage','EP30/EP36 sealed source hashes')
    add('all',next(P.glob('43_*/outputs/summary/input_hashes.csv')),'upstream archive reference','EP43 input hashes')
    for pool in ('300','800'):
        scored=next(P.glob('42_*/state/results/'+('scores.parquet' if pool=='300' else 'wide_scores.parquet')))
        add(pool,scored,'frozen prior experiment scores','44A historic account verification only')
        ref=next(P.glob(f'43_*/outputs/accounts/{pool}/W/R'))
        for name in ('daily.parquet','*/targets.parquet','*/transactions.parquet'):
            for path in sorted(ref.glob(name)):
                add(pool,path,'frozen prior experiment ledger','44A historic account verification only')
    pd.DataFrame(paths).to_csv(OUT/'input_inventory.csv',index=False)
    alternatives = [
        ('CSI1000 historical effective members','BLOCKED_DATA','EP36 historical 300, EP38 historical 800 and local Qlib instrument lists inspected; no 1000 effective-date panel in the project or EP30/EP38 caches. Local a_share_explore/data/cache/index_daily/000852.csv is index history only.'),
        ('versioned historical news','NUMERIC_STATE_ONLY','The registered input archives have daily numeric states. No validated first-release timestamps plus contemporaneous body versions for a continuous news series were identified.'),
        ('first 30 minute VWAP','BLOCKED_DATA','EP36/EP38 include daily OHLC, amount and volume only. Daily VWAP is a distinct execution sensitivity.'),
        ('800 ex 300 total return index','NO_EXACT_INDEX','The exact domain uses CSI800 membership minus the same-day CSI300 mask. Its equal-weight account benchmarks that domain.'),
        ('post-registration forward','PENDING','Historical account observations end on 2026-10-12, before registration on 2026-11-30.'),
    ]
    pd.DataFrame(alternatives,columns=['input','status','evidence']).to_csv(OUT/'conditional_sources.csv',index=False)
    c=json.loads((ROOT/'config.json').read_text())
    assert c['registration_sha256']==sha(ROOT/'REGISTRATION.md')
    assert c['paper_sha256']==sha(next(ROOT.glob('*.pdf')))
    print('verified',len(paths),'source records')


if __name__=='__main__':
    main()

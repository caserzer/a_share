"""Recover additional issuer reports and retain file-level proof independently from cell certification."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import pandas as pd
import requests
import fitz
from filing_inventory import DEST


def fetch(r):
    src=next(DEST.parents[4].glob('43_*/outputs/fundamental/primary_cells'))
    ident=str(r['announcementId'])
    f=src/(ident+'.pdf')
    new=not f.exists()
    if new:f=DEST/(ident+'.pdf')
    url='https://static.cninfo.com.cn/'+r['adjunctUrl']
    row=dict(issuer=r['secCode'],published_ms=r['announcementTime'],id=ident,title=r['announcementTitle'],url=url,new=new)
    try:
        if not f.exists():
            resp=requests.get(url,timeout=(8,35))
            resp.raise_for_status()
            if not resp.content.startswith(b'%PDF'):raise ValueError('non-PDF original')
            f.write_bytes(resp.content)
        with fitz.open(f) as doc:
            row.update(pages=len(doc),path=str(f),sha256=hashlib.sha256(f.read_bytes()).hexdigest())
    except Exception as exc:
        row['error']=repr(exc)
    return row


if __name__=='__main__':
    items={}
    for f in DEST.glob('*.json.gz'):
        for r in json.loads(gzip.decompress(f.read_bytes()))['announcements']:
            if '摘要' not in r['announcementTitle'] and '正文' not in r['announcementTitle']:
                items[str(r['announcementId'])]=r
    with ThreadPoolExecutor(5) as pool:
        rows=list(pool.map(fetch,items.values()))
    d=pd.DataFrame(rows)
    d.to_parquet(DEST/'originals.parquet',index=False)
    print(d.groupby('new').sha256.agg(['size','count']))

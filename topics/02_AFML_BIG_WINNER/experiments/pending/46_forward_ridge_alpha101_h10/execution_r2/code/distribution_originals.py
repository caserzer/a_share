"""Archive issuer implementation notices and locate pages needed for certified event review."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib
import json
import requests
import pandas as pd
import fitz
import re
from urllib.parse import urlsplit
from dividend_catalog import CAT


def canonical_urls(r):
    if urlsplit(r.url).hostname=='www.sse.com.cn':
        return [r.url.replace('https://www.sse.com.cn/','https://static.sse.com.cn/')]
    raw=json.loads(__import__('gzip').decompress((CAT/r.source).read_bytes()))
    for doc in raw['data']:
        if doc['attachPath']==urlsplit(r.url).path:
            return [f"https://static.cninfo.com.cn/finalpage/{r.date}/{doc['annId']}.PDF"]
    return []


def capture(r):
    url=r.url
    row=dict(instrument=r.instrument,announcement=r.date,title=r.title,url=url)
    try:
        host=urlsplit(url).hostname
        if host not in {'www.sse.com.cn','disc.static.szse.cn'}:raise ValueError('unexpected exchange host')
        key=hashlib.sha256(url.encode()).hexdigest()
        out=CAT/'originals'/f'{key}.pdf'
        if not out.exists():
            candidates=canonical_urls(r) if len(__import__('sys').argv)>1 else [url]
            if not candidates:raise ValueError('no canonical archive link')
            url=candidates[0]
            row['retrieved_url']=url
            rsp=requests.get(url,headers={'Referer':'https://www.sse.com.cn/' if host=='www.sse.com.cn' else 'https://www.szse.cn/'},timeout=(8,25))
            rsp.raise_for_status()
            if not rsp.content.startswith(b'%PDF'):raise ValueError('non-PDF exchange attachment')
            out.write_bytes(rsp.content)
        raw=out.read_bytes()
        with fitz.open(stream=raw,filetype='pdf') as doc:
            for n,page in enumerate(doc,1):
                t=re.sub(r'\s','',page.get_text())
                if '除权' in t or '除息' in t:
                    row.setdefault('ex_date_pages',[]).append(n)
                if ('每10股' in t or '每股' in t) and ('现金' in t or '红利' in t):
                    row.setdefault('cash_pages',[]).append(n)
        row.update(path=str(out.relative_to(CAT)),sha256=hashlib.sha256(raw).hexdigest(),size=len(raw))
    except Exception as exc:
        row['error']=repr(exc)
    return row


if __name__=='__main__':
    (CAT/'originals').mkdir(exist_ok=True)
    docs=pd.read_parquet(CAT/'documents.parquet')
    d=docs[docs.title.str.contains('权益分派实施公告|分红派息实施公告|分红派息公告',regex=True)]
    with ThreadPoolExecutor(6) as pool:
        if (CAT/'originals.parquet').exists():
            prior=pd.read_parquet(CAT/'originals.parquet')
            done=prior[prior.sha256.notna()]
            d=d[~d.url.isin(done.url)]
        else:done=pd.DataFrame()
        rows=list(pool.map(capture,d.itertuples(index=False)))
    pd.concat([done,pd.DataFrame(rows)],ignore_index=True).to_parquet(CAT/'originals.parquet',index=False)
    print('selected',len(rows),'archived',sum('sha256' in r for r in rows))

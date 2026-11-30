"""Refresh official financial first-publication and correction catalogues for the two weak years."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime,timezone
import json,gzip,hashlib
import pandas as pd
import requests

DEST=Path(__file__).resolve().parents[1]/'results/disclosures/financial'
URL='https://www.cninfo.com.cn/new/hisAnnouncement/query'


def fetch(sym):
    org=org_ids.get(sym[2:]) or ('gssh0' if sym.startswith('SH') else 'gssz0')+sym[2:]
    rows=[];receipts=[]
    rec=dict(instrument=sym,provider=URL,asof=datetime.now(timezone.utc).isoformat())
    try:
        for page in range(1,501):
            data=dict(pageNum=page,pageSize=30,tabName='fulltext',column='szse',stock=sym[2:]+','+org,
                category='category_ndbg_szsh;category_bndbg_szsh;category_yjdbg_szsh;category_sjdbg_szsh',
                seDate='2019-01-01~2023-12-31',sortName='time',sortType='desc',isHLtitle='true')
            r=requests.post(URL,data=data,headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.cninfo.com.cn/'},timeout=(7,16))
            rec['http_status']=r.status_code;r.raise_for_status();body=r.json()
            found=body.get('announcements') or []
            if not found or any(t['secCode']!=sym[2:] for t in found):raise ValueError('missing/mismatched issuer records')
            sha=hashlib.sha256(r.content).hexdigest()
            (DEST/(sha+'.json.gz')).write_bytes(gzip.compress(r.content,mtime=0));receipts.append(sha)
            rows.extend(found)
            if len(rows)>=body['totalAnnouncement']:break
        if len({x['announcementId'] for x in rows})!=body['totalAnnouncement']:raise ValueError('pagination count mismatch')
        rec.update(status='catalogued',notices=len(rows))
    except Exception as exc:
        rec.update(status='unavailable',error=repr(exc))
    return dict(**rec,pages=receipts)


if __name__=='__main__':
    DEST.mkdir(parents=True,exist_ok=True)
    p=next(DEST.parents[4].glob('43_*/outputs/fundamental/originals/directory.json'))
    org_ids={v['code']:v['orgId'] for v in json.loads(p.read_text())['stockList']}
    universe=pd.read_csv(DEST.parent.parent/'pit_issuers.csv').instrument.unique()
    # A uniform denial from both exchanges and an already cached 1,334-issuer sweep is a source failure.
    pilot=['SH600036','SZ000001','SH600028','SZ000858']
    with ThreadPoolExecutor(3) as workers:
        records=list(workers.map(fetch,pilot))
        if any(r['status']=='catalogued' for r in records):
            records.extend(workers.map(fetch,sorted(set(universe)-set(pilot))))
    (DEST/'index_receipts.json').write_text(json.dumps(records,ensure_ascii=False,indent=1))
    print('queried',len(records),'statuses',pd.Series([r['status'] for r in records]).value_counts().to_dict())

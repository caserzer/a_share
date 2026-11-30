"""Probe both official disclosure catalogues with one known dividend-paying issuer each."""
from pathlib import Path
import hashlib
import json
import requests
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

DEST=Path(__file__).resolve().parents[1]/'results'/'disclosures'
DEST.mkdir(exist_ok=True)
SSE='https://query.sse.com.cn/security/stock/queryCompanyBulletinNew.do'
SZSE='https://www.szse.cn/api/disc/announcement/annList'


def probe(exchange):
    if exchange=='SH':
        params={'SECURITY_CODE':'600036','TITLE':'权益分派','START_DATE':'2022-06-01','END_DATE':'2022-08-01',
                'isPagination':'true','pageHelp.pageSize':25,'pageHelp.pageNo':1,'pageHelp.beginPage':1,'pageHelp.endPage':1}
        url=SSE
    else:
        params=dict(stock=['000001'],channelCode=['listedNotice_disc'],searchKey=['权益分派'],pageSize=50,pageNum=1,seDate=['2022-01-01','2023-12-31'])
        url=SZSE
    row=dict(exchange=exchange,params=params,url=url,observed_utc=datetime.now(timezone.utc).isoformat())
    try:
        r=(requests.get(url,params=params,headers={'Referer':'https://www.sse.com.cn/disclosure/listedinfo/announcement/'},timeout=20)
           if exchange=='SH' else requests.post(url,json=params,timeout=20))
        row.update(status=r.status_code,sha256=hashlib.sha256(r.content).hexdigest())
        (DEST/(row['sha256']+'.raw')).write_bytes(r.content)
        r.raise_for_status()
        j=r.json()
        docs=j['data'] if exchange=='SZ' else [a for g in j['result'] for a in g]
        row['documents']=len(docs)
        for doc in docs:
            link=('https://disc.static.szse.cn'+doc['attachPath']) if exchange=='SZ' else ('https://www.sse.com.cn'+doc['URL'])
            pdf=requests.get(link,timeout=25)
            pdf.raise_for_status()
            if not pdf.content.startswith(b'%PDF'):
                raise ValueError('non-PDF attachment')
            sha=hashlib.sha256(pdf.content).hexdigest()
            (DEST/(sha+'.pdf')).write_bytes(pdf.content)
            row.setdefault('attachments',[]).append(dict(url=link,sha256=sha))
    except (requests.RequestException,ValueError,KeyError) as exc:
        row['error']=str(exc)
    return row


if __name__=='__main__':
    with ThreadPoolExecutor(2) as pool:
        rows=list(pool.map(probe,['SH','SZ']))
    receipt=DEST/('probe-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    receipt.write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    print([(r['exchange'],r.get('status'),r.get('error'),r.get('documents')) for r in rows])
    raise SystemExit(int(all('error' in r for r in rows)))

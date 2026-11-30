"""Archive weak-year dividend title searches for both exchanges, including pre-2022 lookback.

These are discovery indices. Empty title search results do not certify nonpayment.
"""
import gzip
import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import time
import pandas as pd
import requests
from disclosure_probe import DEST,SSE,SZSE

CAT=DEST/'catalog'
CAT.mkdir(exist_ok=True)


def window(spec):
    ex,term,start,end=spec
    eligible=set(pd.read_csv(DEST.parent/'pit_issuers.csv').instrument)
    docs=[]; pages=[]; total=None
    row=dict(exchange=ex,title=term,start=start,end=end)
    try:
        for page in range(1,1001):
            name=f'{ex}-{term}-{start}-{page}.json.gz'
            file=CAT/name
            if file.exists():
                raw=gzip.decompress(file.read_bytes())
            else:
                params=({'SECURITY_CODE':'','TITLE':term,'START_DATE':start,'END_DATE':end,'isPagination':'true',
                    'pageHelp.pageSize':100,'pageHelp.cacheSize':1,'pageHelp.pageNo':page,'pageHelp.beginPage':page,'pageHelp.endPage':page}
                    if ex=='SH' else dict(channelCode=['listedNotice_disc'],searchKey=[term],pageSize=50,pageNum=page,seDate=[start,end]))
                for attempt in range(3):
                    try:
                        r=(requests.get(SSE,params=params,headers={'Referer':'https://www.sse.com.cn/disclosure/listedinfo/announcement/'},timeout=18) if ex=='SH' else requests.post(SZSE,json=params,timeout=18))
                        r.raise_for_status();raw=r.content;json.loads(raw)
                        break
                    except (ValueError,requests.RequestException):
                        if attempt==2:raise
                        time.sleep(1+attempt)
                file.write_bytes(gzip.compress(raw,mtime=0))
            data=json.loads(raw)
            if ex=='SH':
                pg=data['pageHelp'];groups=data['result'];nn=int(pg['total'])
                assert pg['pageNo']==page and data['START_DATE']==start and data['END_DATE']==end
                records=[x for z in groups for x in z];size=int(pg['pageSize']);count=len(groups)
            else:
                nn=int(data['announceCount']);records=data['data'];size=50;count=len(records)
            if total is None:total=nn
            assert total==nn and count==min(size,max(0,total-(page-1)*size)),(count,total,page,size)
            pages.append(dict(file=name,sha256=hashlib.sha256(raw).hexdigest(),rows=count))
            for v in records:
                codes=[v['SECURITY_CODE']] if ex=='SH' else v['secCode']
                dt=(v['SSEDATE'] if ex=='SH' else v['publishTime'])[:10]
                assert start<=dt<=end
                for code in codes:
                    if ex+code not in eligible:continue
                    link=('https://www.sse.com.cn'+v['URL'] if ex=='SH' else 'https://disc.static.szse.cn'+v['attachPath'])
                    docs.append(dict(instrument=ex+code,date=dt,title=v.get('TITLE',v.get('title')),url=link,source=name))
            if page>=max(1,math.ceil(total/size)):break
        row['status']='catalogued'
    except Exception as exc:
        row.update(status='partial',error=repr(exc))
    return {**row,'observed':datetime.now(timezone.utc).isoformat(),'total':total,'pages':pages,'docs':docs}


if __name__=='__main__':
    specs=[]
    for q in pd.period_range('2021Q1','2023Q4',freq='Q'):
        dates=(str(q.start_time.date()),str(q.end_time.date()))
        for ex in ['SH','SZ']:
            for term in ['权益分派','分红派息']:
                specs.append((ex,term,*dates))
    with ThreadPoolExecutor(4) as workers:
        results=list(workers.map(window,specs))
    (CAT/'manifest.json').write_text(json.dumps(results,ensure_ascii=False,indent=1))
    docs=pd.DataFrame([d for r in results for d in r['docs']]).drop_duplicates(['instrument','url'])
    docs.to_parquet(CAT/'documents.parquet',index=False)
    print('windows',pd.Series([r['status'] for r in results]).value_counts().to_dict(),'documents',len(docs),'issuers',docs.instrument.nunique())

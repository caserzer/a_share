"""Complete market-index, capitalization and SW industry inputs for rolling Alpha101 features."""
import sys,json,gzip,hashlib
from pathlib import Path
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor
import requests
from dotenv import dotenv_values
import pandas as pd
from live_inputs import ROOT,RUN


def run(signal):
    dest=RUN/'forward/input_checks'/signal/'supplement'
    dest.mkdir(exist_ok=True,parents=True)
    token=dotenv_values(ROOT/'topics/01_askhare_qlib/.env')['TUSHARE_TOKEN']
    end=signal.replace('-','')
    requestlog=[]
    def fetch(api,params,fields,name):
        file=dest/(name+'.json.gz')
        if file.exists():
            raw=gzip.decompress(file.read_bytes())
        else:
            r=requests.post('https://api.tushare.pro',json=dict(api_name=api,params=params,fields=fields,token=token),timeout=30)
            r.raise_for_status();raw=r.content
            if json.loads(raw).get('code')!=0:raise RuntimeError((api,json.loads(raw).get('code')))
            file.write_bytes(gzip.compress(raw,mtime=0))
        data=json.loads(raw)['data']
        requestlog.append(dict(api=api,params=params,fields=fields,file=file.name,sha256=hashlib.sha256(raw).hexdigest(),rows=len(data['items'])))
        return pd.DataFrame(data['items'],columns=data['fields'])
    ix=fetch('index_daily',dict(ts_code='000300.SH',start_date='20260901',end_date=end),'ts_code,trade_date,close','index')
    def cap(dt):
        val=fetch('daily_basic',dict(trade_date=dt),'ts_code,trade_date,total_mv,turnover_rate','basic-'+dt)
        assert len(val)>300 and not val.ts_code.duplicated().any()
        return val
    def industry(pair):
        code,new=pair
        data=fetch('index_member_all',dict(l1_code=code,is_new=new),'',code+'_'+new)
        if len(data)<2000:return data
        children=l2[l2.parent_code.eq(l1.set_index('index_code').at[code,'industry_code'])]
        assert len(children)
        frames=[]
        for sub in children.index_code:
            s=fetch('index_member_all',dict(l2_code=sub,is_new=new),'',sub+'_'+new)
            assert len(s)<2000
            frames.append(s)
        return pd.concat(frames)
    l1=fetch('index_classify',dict(level='L1',src='SW2021'),'','industries-L1')
    l2=fetch('index_classify',dict(level='L2',src='SW2021'),'','industries-L2')
    with ThreadPoolExecutor(4) as pool:
        capdata=list(pool.map(cap,sorted(ix[ix.trade_date>='20261009'].trade_date)))
        groups=list(pool.map(industry,[(k,tag) for k in l1.index_code for tag in ['Y','N']]))
    pd.concat(capdata,ignore_index=True).to_parquet(dest/'basic.parquet',index=False)
    pd.concat(groups,ignore_index=True).drop_duplicates().to_parquet(dest/'members.parquet',index=False)
    (dest/'receipt.json').write_text(json.dumps(dict(observed=datetime.now(timezone.utc).isoformat(),requests=sorted(requestlog,key=lambda r:r['file'])),indent=1))
    print(len(requestlog),len(ix),sum(map(len,capdata)))


if __name__=='__main__':
    run(sys.argv[1])

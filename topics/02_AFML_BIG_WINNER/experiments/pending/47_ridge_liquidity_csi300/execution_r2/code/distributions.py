"""Read-only vendor query for dated cash payment and bonus-share listing fields."""
from paths47 import *
import gzip, requests, time, sys
from dotenv import dotenv_values
import concurrent.futures
import os
BASE = RUN / 'sources/dividend'
FIELDS = 'ts_code,end_date,div_proc,stk_div,stk_bo_rate,stk_co_rate,cash_div_tax,record_date,ex_date,pay_date,div_listdate,imp_ann_date'
def fetch(code):
    path=BASE/(code+'.json.gz')
    if path.exists():
        return
    ts=code[2:]+'.'+code[:2]
    for n in range(3):
        r=requests.post('https://api.tushare.pro',json=dict(api_name='dividend',token=TOKEN,params={'ts_code':ts},fields=FIELDS),timeout=(8,35))
        r.raise_for_status()
        data=r.json()
        if data['code']==0:
            assert data['data']['fields']==FIELDS.split(',') and len(data['data']['items'])<6000
            path.with_suffix(f'.{os.getpid()}.tmp').write_bytes(gzip.compress(r.content,mtime=0))
            path.with_suffix(f'.{os.getpid()}.tmp').replace(path)
            return
        if n==2: raise RuntimeError(str(data['msg']).replace(TOKEN,'[redacted]'))
        time.sleep(2)
if __name__=='__main__':
    TOKEN=dotenv_values(ROOT.parents[4]/'topics/01_askhare_qlib/.env').get('TUSHARE_TOKEN')
    assert TOKEN
    BASE.mkdir(exist_ok=True,parents=True)
    symbols = pd.read_parquet(WIDE/'close.parquet').columns
    universe=sorted(set(symbols)|set(pd.read_parquet(PRIVATE/'close.parquet').columns))
    if '--reverse' in sys.argv:
        missing=[s for s in reversed(universe) if not (BASE/(s+'.json.gz')).exists()]
        with concurrent.futures.ThreadPoolExecutor(3) as executor:
            list(executor.map(fetch,missing))
    else:
        for code in (['SH600000'] if '--probe' in sys.argv else universe):
            fetch(code)

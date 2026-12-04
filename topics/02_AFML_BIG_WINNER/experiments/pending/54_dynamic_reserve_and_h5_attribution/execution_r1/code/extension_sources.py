"""Retrieve dated extension inputs from the project's existing Tushare provider and record actual coverage."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import gzip
from pathlib import Path
import requests
from dotenv import dotenv_values
from env54 import *

def main():
    first,last="20261009",CFG["registered_on"].replace("-","")
    repo=next(p for p in ROOT.parents if (p/"topics/01_askhare_qlib").is_dir())
    token=dotenv_values(repo/"topics/01_askhare_qlib/.env").get("TUSHARE_TOKEN")
    dest=RUN/"extension_inputs";dest.mkdir(exist_ok=True)
    specs=[
        ("index_daily",dict(ts_code="H00300.CSI",start_date=first,end_date=last),"ts_code,trade_date,close"),
        ("trade_cal",dict(exchange="SSE",start_date=first,end_date="20261212"),"exchange,cal_date,is_open"),
        ("daily",dict(ts_code="600519.SH",start_date=first,end_date=last),"ts_code,trade_date,open,high,low,close,vol,amount"),
        ("stk_limit",dict(trade_date=last),"ts_code,trade_date,up_limit,down_limit")]
    for code in CFG["rules"]["fund"]["codes"]:
        specs.extend([(api,dict(ts_code=code,start_date=first,end_date=last),"") for api in ("fund_daily","fund_adj")])
        specs.append(("fund_div",dict(ts_code=code),""))
    def request(spec):
        api,params,fields=spec;key=api+"_"+params.get("ts_code",params.get("exchange","all"))
        file=dest/(key+".json.gz")
        row=dict(api=api,params=params,checked_at=datetime.now(timezone.utc).isoformat())
        try:
            if not token: raise ValueError("unavailable project credential")
            if file.exists(): body=gzip.decompress(file.read_bytes())
            else:
                res=requests.post("https://api.tushare.pro",json=dict(api_name=api,token=token,params=params,fields=fields),timeout=(5,20))
                res.raise_for_status();body=res.content
            obj=json.loads(body);row["provider_code"]=obj.get("code")
            if obj.get("code")!=0: return row|{"status":"PROVIDER_ERROR"}
            tab=pd.DataFrame(obj["data"]["items"],columns=obj["data"]["fields"])
            if not file.exists(): file.write_bytes(gzip.compress(body,mtime=0))
            dt=next((k for k in ("trade_date","cal_date","ex_date") if k in tab.columns),None)
            ds=tab[dt].dropna().astype(str) if dt else pd.Series(dtype=str)
            row.update(rows=len(tab),last=max(ds,default=None),sha256=digest(file),source=file.name,status="OBSERVED")
        except (requests.RequestException,ValueError) as e:
            row.update(status="UNAVAILABLE",error=type(e).__name__)
        return row
    with ThreadPoolExecutor(4) as pool: rows=list(pool.map(request,specs))
    jsonout(dest/"coverage.json",rows)
    print([(r["api"],r["status"],r.get("rows"),r.get("last"),r.get("error")) for r in rows])
    return int(any(r["status"]=="UNAVAILABLE" for r in rows))
if __name__=="__main__": raise SystemExit(main())

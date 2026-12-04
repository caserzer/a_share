"""Fetch the public window once, preserving dated snapshots and unsuccessful availability checks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import time
import requests
from dotenv import dotenv_values
from env54 import *

DEST=RUN/"extension_inputs"
FIRST,END="20261009",CFG["registered_on"].replace("-","")
E46=next(ROOT.parent.glob("46_*"))/"execution_r2"
SIGNAL="2026-12-03"

def table(obj):
    data=obj["data"]
    return pd.DataFrame(data["items"],columns=data["fields"])

def raw(path):
    return json.loads(gzip.decompress(path.read_bytes()))

def sources():
    repo=next(p for p in ROOT.parents if (p/"topics/01_askhare_qlib").is_dir())
    token=dotenv_values(repo/"topics/01_askhare_qlib/.env")["TUSHARE_TOKEN"]
    folder=DEST/"market";folder.mkdir(exist_ok=True)
    days=table(raw(DEST/"trade_cal_SSE.json.gz")).query("is_open==1").cal_date
    fields={"daily":"ts_code,trade_date,open,high,low,close,pre_close,vol,amount",
            "stk_limit":"ts_code,trade_date,up_limit,down_limit","suspend_d":"ts_code,trade_date,suspend_type,suspend_timing",
            "dividend":""}
    specs=[(api,{"ex_date" if api=="dividend" else "trade_date":day},cols,api+"-"+day)
           for day in sorted(days[days.between(FIRST,END)]) for api,cols in fields.items()]
    specs += [("dividend",{"record_date":day},"","record-"+day) for day in sorted(days[days.between(FIRST,END)])]
    def fetch(spec):
        api,params,fields,name=spec
        file=folder/(name+".json.gz")
        rec=dict(api=api,params=params,file=file.name,observed=datetime.now(timezone.utc).isoformat())
        for attempt in range(3):
            try:
                if file.exists(): obj=raw(file)
                else:
                    resp=requests.post("https://api.tushare.pro",json=dict(api_name=api,token=token,params=params,fields=fields),timeout=(5,22))
                    resp.raise_for_status();obj=resp.json()
                    if obj.get("code")!=0: raise ValueError("provider code "+str(obj.get("code")))
                    file.write_bytes(gzip.compress(resp.content,mtime=0))
                tab=table(obj)
                if len(tab)>=6000: raise ValueError("daily API row cap requires pagination")
                return rec|dict(status="OBSERVED",rows=len(tab),sha256=digest(file))
            except (ValueError,requests.RequestException) as exc:
                error=type(exc).__name__+(" "+str(exc) if isinstance(exc,ValueError) else "")
                if attempt<2: time.sleep(1+attempt)
        return rec|dict(status="UNAVAILABLE",error=error)
    with ThreadPoolExecutor(5) as pool: log=list(pool.map(fetch,specs))
    jsonout(folder/"checks.json",log)
    print("market partitions",len(log),pd.Series(r["status"] for r in log).value_counts().to_dict(),flush=True)

def dated_rights():
    url="https://datacenter-web.eastmoney.com/api/data/v1/get"
    params=dict(reportName="RPT_IPO_ALLOTMENT",columns="ALL",sortColumns="EQUITY_RECORD_DATE,SECURITY_CODE",
                sortTypes="-1,1",pageSize="500",pageNumber="1",source="HSF10",client="PC")
    rec=dict(observed=datetime.now(timezone.utc).isoformat(),url=url,query=params)
    try:
        resp=requests.get(url,params=params,timeout=(6,25));resp.raise_for_status()
        obj=resp.json(); records=pd.DataFrame(obj["result"]["data"])
        dates=pd.to_datetime(records.EQUITY_RECORD_DATE).dropna()
        assert dates.is_monotonic_decreasing and dates.min()<pd.Timestamp(FIRST)
        file=DEST/"rights_latest.json.gz";file.write_bytes(gzip.compress(resp.content,mtime=0))
        rec.update(rows=len(records),sha256=digest(file),latest=dates.max().isoformat(),status="OBSERVED")
    except (requests.RequestException,ValueError,TypeError,KeyError,AssertionError) as exc: rec.update(error=type(exc).__name__,status="UNAVAILABLE")
    jsonout(DEST/"rights_check.json",rec);print("rights",rec["status"],flush=True)

def source_compatible():
    sys.path.insert(0,str(E46/"code"))
    import forward_bars, forward_supplement, membership_probe
    stage=RUN/"extension_inputs/source_compatible"
    for module in [forward_bars,forward_supplement,membership_probe]: module.RUN=stage
    base=stage/"forward/input_checks"/SIGNAL
    old=E46/"forward/input_checks/2026-11-30"
    # Previous archived snapshots predate the four additional sessions.
    for name in ["membership","supplement"]:
        dest=base/name;dest.mkdir(parents=True,exist_ok=True)
        paths=sorted((old/name).glob("*.csv" if name=="membership" else "basic-*.json.gz"))
        for p in paths:
            dst=dest/p.name
            if not dst.exists(): dst.write_bytes(p.read_bytes())
    def bars_and_members():
        membership_probe.run(SIGNAL)
        checks=json.loads((base/"membership/checks.json").read_text())["requests"]
        if any("error" in s for s in checks): print("membership source incomplete",flush=True)
        forward_bars.run(SIGNAL)
    with ThreadPoolExecutor(2) as pool:
        jobs=[pool.submit(fn) for fn in (bars_and_members,lambda:forward_supplement.run(SIGNAL))]
        for j in jobs:
            try:j.result()
            except Exception as e: print("source collection error",type(e).__name__,str(e)[:220],flush=True)
if __name__=="__main__":
    with ThreadPoolExecutor(3) as pool:
        futures=[pool.submit(fn) for fn in (sources,dated_rights,source_compatible)]
        for f in futures: f.result()

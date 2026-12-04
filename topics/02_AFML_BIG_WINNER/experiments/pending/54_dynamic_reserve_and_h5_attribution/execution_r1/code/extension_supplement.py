"""Complete adjustment, entitlement and calendar evidence used for the extended book."""
from concurrent.futures import ThreadPoolExecutor
from extension_collect import *
def fetch_more():
    repo=next(p for p in ROOT.parents if (p/"topics/01_askhare_qlib").is_dir())
    token=dotenv_values(repo/"topics/01_askhare_qlib/.env")["TUSHARE_TOKEN"];dest=DEST/"market"
    all_days=table(raw(DEST/"trade_cal_SSE.json.gz")).query("is_open==1").cal_date
    dates=sorted(all_days[all_days.between(FIRST,END)])
    specs=[("adj_factor",dict(trade_date=d),"ts_code,trade_date,adj_factor","adj_factor-"+d) for d in dates]
    specs.extend([("index_daily",dict(ts_code="H00300.CSI",start_date="20260901",end_date=END),"ts_code,trade_date,close,open","benchmark_all"),
                 ("trade_cal",dict(exchange="SSE",start_date=FIRST,end_date="20261231"),"exchange,cal_date,is_open","calendar_to_year_end")])
    def request(x):
        api,params,fields,name=x;p=dest/(name+".json.gz")
        for attempt in range(3):
            try:
                if p.is_file() and name!="benchmark_all": data=raw(p)
                else:
                    res=requests.post("https://api.tushare.pro",json=dict(api_name=api,params=params,fields=fields,token=token),timeout=(5,22))
                    res.raise_for_status();data=res.json()
                    if data["code"]!=0:raise ValueError("provider_error")
                    p.write_bytes(gzip.compress(res.content,mtime=0))
                f=table(data); assert 0<len(f)<6000
                return dict(api=api,params=params,rows=len(f),file=p.name,sha256=digest(p),observed=datetime.now(timezone.utc).isoformat(),status="OBSERVED")
            except (ValueError,requests.RequestException,AssertionError) as e: error=type(e).__name__; time.sleep(1)
        return dict(api=api,params=params,status="UNAVAILABLE",error=error)
    with ThreadPoolExecutor(4) as pool: log=list(pool.map(request,specs))
    jsonout(dest/"supplement_checks.json",log)
    print("adjustment and index",len(log),sum(r["status"]=="OBSERVED" for r in log),flush=True)

def actions():
    url="https://datacenter-web.eastmoney.com/api/data/v1/get"
    dest=DEST/"market";start="2026-10-09";last=CFG["registered_on"]
    spec=dict(reportName="RPT_SHAREBONUS_DET",columns="ALL",filter=f"(EX_DIVIDEND_DATE>='{start}')(EX_DIVIDEND_DATE<='{last}')",pageSize="500",source="HSF10",client="PC",sortColumns="EX_DIVIDEND_DATE,SECURITY_CODE",sortTypes="1,1")
    path=dest/"corporate_check.json"
    try:
        pages=1;i=1; joined=[]
        while i<=pages:
            res=requests.get(url,params=spec|dict(pageNumber=i),timeout=(5,28));res.raise_for_status()
            obj=res.json(); body=obj.get("result")
            if not body or not obj["success"]: raise ValueError(str(obj.get("message")))
            pages=body["pages"]; joined+=body["data"]
            (dest/f"corporate-{i:02}.json.gz").write_bytes(gzip.compress(res.content,mtime=0));i+=1
        assert len(joined)==int(body["count"])
        jsonout(path,dict(status="OBSERVED",query=spec,rows=len(joined),pages=pages,observed=datetime.now(timezone.utc).isoformat()))
    except (ValueError,requests.RequestException,AssertionError) as exc:
        jsonout(path,dict(status="UNAVAILABLE",error=str(exc)[:180],query=spec))
    print("corporate",json.loads(path.read_text())["status"],flush=True)

def member_check():
    sys.path.insert(0,str(E46/"code"))
    import membership_probe as mp
    dest=DEST/"source_compatible/forward/input_checks"/SIGNAL/"membership"
    for i in range(3):
        try:
            if mp.bs.login().error_code!="0":raise ValueError("login")
            result=mp.bs.query_hs300_stocks(date=SIGNAL)
            if result.error_code!="0":raise ValueError(result.error_msg)
            df=result.get_data();assert len(df)==300
            path=dest/(SIGNAL+".csv");df.to_csv(path,index=False)
            info=dict(status="OBSERVED",requested=SIGNAL,published=df.updateDate.unique().tolist(),rows=len(df),sha256=digest(path))
            break
        except Exception as exc: info=dict(status="UNAVAILABLE",error=type(exc).__name__)
        finally: mp.bs.logout()
    jsonout(dest/"last_vintage.json",info);print("membership",info["status"],flush=True)
if __name__=="__main__":
    with ThreadPoolExecutor(3) as pool:
        jobs=[pool.submit(fn) for fn in (actions,fetch_more,member_check)]
        for j in jobs:j.result()

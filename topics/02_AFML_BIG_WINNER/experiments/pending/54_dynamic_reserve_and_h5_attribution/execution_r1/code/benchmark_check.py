"""Check matching terminal benchmark opens and the as-of close without replacing scores or signals."""
from datetime import datetime,timezone
from extension_collect import *
def main():
    dest=RUN/"benchmark_sources";dest.mkdir(exist_ok=True)
    repo=next(p for p in ROOT.parents if (p/"topics/01_askhare_qlib").is_dir())
    token=dotenv_values(repo/"topics/01_askhare_qlib/.env")["TUSHARE_TOKEN"]
    records=[]
    url="https://www.csindex.com.cn/csindex-home/perf/index-perf"
    for code in ("H00300","000300"):
        try:
            query=dict(indexCode=code,startDate="20261008",endDate=END)
            r=requests.get(url,params=query,headers={"User-Agent":"Mozilla/5.0","Referer":"https://www.csindex.com.cn/"},timeout=(5,18));r.raise_for_status()
            obj=r.json()
            rows=pd.DataFrame(obj["data"])
            if rows.empty:raise ValueError("no published rows")
            file=dest/(code+".json.gz");file.write_bytes(gzip.compress(r.content,mtime=0))
            records.append(dict(source="CSI",code=code,rows=len(rows),fields=rows.columns.tolist(),observed=datetime.now(timezone.utc).isoformat(),sha256=digest(file)))
        except (ValueError,requests.RequestException,TypeError,KeyError) as e:
            records.append(dict(source="CSI",code=code,error=type(e).__name__,observed=datetime.now(timezone.utc).isoformat()))
    for code in ("H00300.CSI",):
        try:
            r=requests.post("https://api.tushare.pro",json=dict(api_name="index_daily",params=dict(ts_code=code,start_date="20261008",end_date=END),fields="ts_code,trade_date,open,close",token=token),timeout=(5,18))
            r.raise_for_status();df=table(r.json());file=dest/(code+".json.gz");file.write_bytes(gzip.compress(r.content,mtime=0))
            records.append(dict(source="Tushare",code=code,rows=len(df),opens=int(df.open.notna().sum()),last=df.trade_date.max(),observed=datetime.now(timezone.utc).isoformat(),sha256=digest(file)))
        except (ValueError,requests.RequestException,TypeError,KeyError) as e:
            records.append(dict(source="Tushare",code=code,error=type(e).__name__,observed=datetime.now(timezone.utc).isoformat()))
    jsonout(dest/"checks.json",records);print(records)
if __name__=="__main__":main()

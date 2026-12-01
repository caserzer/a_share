from paths47 import *
from datetime import datetime,timezone
import gzip
def run():
    rows=[]
    for f in sorted((RUN/'sources/dividend').glob('*.json.gz')):
        body=gzip.decompress(f.read_bytes());d=json.loads(body)
        assert d['code']==0
        s=pd.DataFrame(d['data']['items'],columns=d['data']['fields'])
        code=f.name.split('.')[0];ts=code[2:]+'.'+code[:2]
        assert s.ts_code.eq(ts).all()
        ex=s[s.div_proc.eq('实施') & s.ex_date.notna()]
        v=ex.ex_date
        rows.append((ts,len(s),len(ex),v.min() if len(v) else None,v.max() if len(v) else None,
                     datetime.fromtimestamp(f.stat().st_mtime,timezone.utc).isoformat(),digest(f),hashlib.sha256(body).hexdigest()))
    table=pd.DataFrame(rows,columns='query_ts_code rows implemented_with_ex_date first_ex_date last_ex_date file_written_utc gzip_sha256 response_sha256'.split())
    required=set(pd.read_parquet(PRIVATE/'close.parquet').columns)|set(pd.read_parquet(WIDE/'close.parquet').columns)
    assert set(table.query_ts_code.str[-2:]+table.query_ts_code.str[:6])==required
    table.to_csv(RUN/'dividend_receipts.csv',index=False)
if __name__=='__main__':run()

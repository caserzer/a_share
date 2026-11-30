"""Query the original CSI300 membership provider for every weekly vintage since the archive."""
import sys
from pathlib import Path
from datetime import datetime,timezone
import socket
import json
import hashlib
import pandas as pd
import argparse

sys.path.insert(0,str(Path.home()/'.cache/a_share/ep30_d2/backfill_v2/vendor'))
import baostock as bs
from live_inputs import RUN

def run(signal):
    root=RUN/'forward/input_checks'/signal/'membership'
    root.mkdir(exist_ok=True,parents=True)
    rows=[]
    socket.setdefaulttimeout(12)
    try:
        conn=bs.login()
        if conn.error_code!='0':
            raise RuntimeError(conn.error_code+' '+conn.error_msg)
        dates=pd.date_range('2026-10-12',signal,freq='W-FRI').union(pd.DatetimeIndex([pd.Timestamp(signal)]))
        for t in dates:
            text=t.date().isoformat()
            q=bs.query_hs300_stocks(date=text)
            if q.error_code!='0':raise ValueError(q.error_msg)
            f=q.get_data()
            path=root/(text+'.csv')
            f.to_csv(path,index=False)
            rows.append(dict(request=text,rows=len(f),published_dates=sorted(f.updateDate.unique()),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    except Exception as exc:
        rows.append(dict(error=repr(exc)))
    finally:
        try:bs.logout()
        except Exception:pass
    (root/'checks.json').write_text(json.dumps(dict(observed=datetime.now(timezone.utc).isoformat(),requests=rows),indent=2))
    print(rows)

if __name__=='__main__':
    run(sys.argv[1])

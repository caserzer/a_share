"""Retry only missing source-compatible stock tapes with independent short BaoStock sessions."""
from concurrent.futures import ProcessPoolExecutor
from extension_collect import *
sys.path.insert(0,str(E46/"code"))
import forward_bars
def main():
    b=DEST/"source_compatible/forward/input_checks"/SIGNAL
    root=b/"bars";rp=root/"receipt.json";first=root/"initial_attempt.json"
    if not first.exists():first.write_bytes(rp.read_bytes())
    old=json.loads(rp.read_text());syms=sorted({v.replace(".","").upper() for p in (b/"membership").glob("*.csv") for v in pd.read_csv(p).code})
    valid={r["stock"]:r for r in old["bars"] if "bars_sha256" in r}
    for attempt in range(4):
        missing=[s for s in syms if s not in valid]
        if not missing:break
        width=8 if attempt<2 else 2
        jobs=[(root,SIGNAL,missing[k:k+width]) for k in range(0,len(missing),width)]
        with ProcessPoolExecutor(3) as workers:
            for rec in workers.map(forward_bars.bars,jobs):
                valid.update({r["stock"]:r for r in rec if "bars_sha256" in r})
    rows=[valid.get(s,dict(stock=s,error="missing after targeted retries")) for s in syms]
    jsonout(rp,old|dict(bars=rows,observed=datetime.now(timezone.utc).isoformat()))
    print("verified tapes",len(valid),"/",len(syms),flush=True)
    return int(len(valid)!=len(syms))
if __name__=="__main__":raise SystemExit(main())

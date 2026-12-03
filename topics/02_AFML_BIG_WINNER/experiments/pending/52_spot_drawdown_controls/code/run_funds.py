import multiprocessing as mp
from pathlib import Path
import funds52
import runtime52 as rt

DEPS=tuple(Path(f).resolve() for f in (__file__,rt.__file__,funds52.__file__))

def run(task):
    name,phase=task
    if not rt.complete(name,phase,DEPS):
        rt.save_book(funds52.FundBook(context,market,name,phase),name,phase,DEPS)
    return name,phase

if __name__=="__main__":
    import pandas as pd
    context=rt.engine.context()
    days=rt.engine.parent.DAYS
    dates=days[(days>="2021-01-08")&(days<="2026-10-12")]
    market=funds52.FundMarket(dates,("511010.SH","518880.SH","511360.SH"))
    pd.DataFrame(market.coverage).to_csv(rt.OUT/"etf_coverage.csv",index=False)
    tasks=[(n,p) for p in rt.CONFIG["phases"] for n in rt.CONFIG["arms"] if n.startswith("F")]
    with mp.get_context("fork").Pool(6) as pool:
        for name,phase in pool.imap_unordered(run,tasks,chunksize=1):
            print(name,phase,flush=True)

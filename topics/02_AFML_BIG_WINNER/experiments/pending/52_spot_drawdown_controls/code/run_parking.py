import multiprocessing as mp
from pathlib import Path
import pandas as pd
import yaml
import funds52
import runtime52 as rt
from statistics51 import benchmark

DEPS=tuple(Path(f).resolve() for f in (__file__,rt.__file__,funds52.__file__,
                      rt.ROOT/"parking.yaml",rt.ROOT/"parking-registration.sha256"))

class ParkingBook(funds52.FundBook):
    def __init__(self,ctx,market,name,phase,vol):
        super().__init__(ctx,market,name,phase)
        self.cash[:self.rs]=rt.CAP*.7/self.rs
        self.cash[self.rs:]=rt.CAP*.3/self.hs
        self.initial=self.cash.copy()
        self.money=0
        self.prev_defense=0.
        self.vol=vol
        self.controls=[]

    def instruction(self):
        self.pending_transfer=funds52.cents((1-self.e)*self.prev_total-self.prev_defense)

    def step(self,i):
        days=rt.engine.parent.DAYS
        sigma=self.vol.loc[days[i-1]]
        self.e=min(1.,.13/sigma) if pd.notna(sigma) and sigma>0 else 1.
        self.controls.append((i,str(days[i-1].date()),self.e))
        super().step(i)

    def supplement(self,frames):
        super().supplement(frames)
        frames["control"]=pd.DataFrame(self.controls,columns=["i","signal_date","target_eq"])

def run(task):
    name,phase=task
    if not rt.complete(name,phase,DEPS):
        rt.save_book(ParkingBook(context,market,name,phase,vol),name,phase,DEPS)
    return name,phase

if __name__=="__main__":
    import subprocess
    subprocess.run(["sha256sum","--quiet","-c","parking-registration.sha256"],cwd=rt.ROOT,check=True)
    extra=yaml.safe_load((rt.ROOT/"parking.yaml").read_text())["arms"]
    rt.CONFIG["arms"].update(extra)
    context=rt.engine.context()
    days=rt.engine.parent.DAYS
    dates=days[(days>="2021-01-08")&(days<="2026-10-12")]
    market=funds52.FundMarket(dates,("511010.SH","518880.SH","511360.SH"))
    vol=benchmark().pct_change(fill_method=None).rolling(20).std(ddof=1)*252**.5
    with mp.get_context("fork").Pool(6) as pool:
        for name,phase in pool.imap_unordered(run,[(n,p) for n in extra for p in (0,1)]):
            print(name,phase,flush=True)

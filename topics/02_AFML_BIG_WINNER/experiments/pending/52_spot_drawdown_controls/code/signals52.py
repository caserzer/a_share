"""Dated market, shadow portfolio, sector and matured score inputs for EP52."""
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd

import runtime52 as rt
from statistics51 import benchmark


def sector_panel(days, symbols):
    src = pd.read_parquet(Path.home()/".cache/a_share/ep32/industry_v1/members.parquet")
    src["instrument"] = src.ts_code.str[-2:]+src.ts_code.str[:6]
    codes = sorted(src.l2_code.dropna().unique())
    labels = {v:i+1 for i,v in enumerate(codes)}
    panel = np.zeros((len(days),len(symbols)),dtype=np.int16)
    for symbol,group in src.groupby("instrument"):
        if symbol not in symbols:
            continue
        j=symbols.get_loc(symbol)
        ambiguous=np.zeros(len(days),bool)
        for x in group.itertuples():
            start=pd.to_datetime(x.in_date,format="%Y%m%d")
            end=pd.to_datetime(x.out_date,format="%Y%m%d")
            used=days>start
            if pd.notna(end):
                used &= days<end
            v=labels.get(x.l2_code,0)
            ambiguous |= (days==start) | (days==end) | (used & ((panel[:,j]!=0)&(panel[:,j]!=v) | (v==0)))
            panel[used,j]=v
        panel[ambiguous,j]=0
    return panel


def known_events(days,symbols):
    path=next(rt.PENDING.glob("38_*/rounds/95_announced_unlock/results"))
    docs=pd.read_csv(path/"documents.csv",dtype={"id":str},parse_dates=["known","unlock"])
    for e in pd.read_csv(path/"manual.csv",dtype={"id":str}).itertuples():
        mask=docs.id.eq(e.id)
        docs.loc[mask,"status"]=e.status
        docs.loc[mask,"unlock"]=pd.to_datetime(e.unlock)
    docs=docs[docs.status.isin(["unique","manual"]) & docs.unlock.ge(docs.known)
              & ~docs.title.str.contains("更正|补充|取消|撤销|延期")]
    events=defaultdict(set)
    for x in docs.itertuples():
        if x.instrument in symbols:
            for i in range(days.searchsorted(x.known,side="right"),days.searchsorted(x.unlock,side="right")):
                events[i].add(symbols.get_loc(x.instrument))
    return events


def rank_bucket(rank,n):
    return np.searchsorted([.01,.03,.05,.10,1.],np.asarray(rank)/n,side="left")


def opportunity(qfq, universe, symbol_index, days):
    i=universe.entry_idx.to_numpy()
    j=symbol_index.get_indexer(universe.instrument)
    assert min(j)>=0
    result={}
    for h,col in [(10,"r"),(5,"q")]:
        end=i+h
        valid=end<len(days)
        with np.errstate(invalid="ignore",divide="ignore"):
            gain=qfq[end[valid],j[valid]]/qfq[i[valid],j[valid]]-1
        bins=rank_bucket(universe[col],universe.N)[valid]
        df=pd.DataFrame({"maturity":end[valid],"bin":bins,"ret":gain})
        matured=df.groupby(["maturity","bin"]).ret.mean().unstack().reindex(index=range(len(days)),columns=range(5))
        # An order dated i can only see outcomes through the preceding close.
        result[h]=matured.rolling(120,min_periods=20).mean().shift(1).to_numpy()-.002
    return result


def volatility(ret,n=20):
    return ret.rolling(n).std(ddof=1)*np.sqrt(252)


class Inputs:
    def __init__(self,ctx):
        m, groups = ctx[:2]
        days=rt.engine.parent.DAYS
        prices=pd.read_parquet(rt.engine.PRIVATE/"qfq_close.parquet").reindex(index=days,columns=m.symbols)
        ret=prices.pct_change(fill_method=None)
        self.returns=ret.to_numpy()
        self.vol=volatility(ret).to_numpy()
        self.ret5=prices.pct_change(5,fill_method=None).to_numpy()
        bench=benchmark().reindex(days)
        index=bench.pct_change(fill_method=None)
        self.index_vol=volatility(index).to_numpy()
        self.downside=(index.clip(upper=0).pow(2).rolling(20).mean()*252).pow(.5).to_numpy()
        self.index20=bench.pct_change(20,fill_method=None).to_numpy()
        self.sectors=sector_panel(days,m.symbols)
        self.events=known_events(days,m.symbols)
        self.beta=(ret.rolling(60,min_periods=30).cov(index)
                   .div(index.rolling(60,min_periods=30).var(),axis=0)).to_numpy()
        self.breadth=np.full(len(days),np.nan)
        self.dispersion=np.full(len(days),np.nan)
        for i,g in groups.items():
            obs=self.returns[i-1,list(g.r)]
            obs=obs[np.isfinite(obs)]
            if len(obs)>=30:
                self.breadth[i-1]=np.mean(obs<0)
                self.dispersion[i-1]=obs.std(ddof=1)
        self.disp_median=pd.Series(self.dispersion).rolling(120).median().to_numpy()
        universe=pd.read_parquet(next(rt.PENDING.glob("48_*/execution_r2/results/F0/universe.parquet")))
        self.opportunity=opportunity(prices.to_numpy(),universe,m.symbols,days)
        self.shadow={}
        for phase in (0,1):
            base=rt.parent_folder("C00",phase)
            daily=pd.read_parquet(base/"daily.parquet").iloc[:-1].set_index("i")
            legs=pd.read_parquet(base/"corridor.parquet").set_index("i").loc[daily.index]
            assert legs.net_to_ridge.eq(0).all()
            ids=pd.RangeIndex(len(days))
            v=daily.nav.reindex(ids)
            leg=legs[["ridge_cents","h5_cents"]].reindex(ids).pct_change(fill_method=None)
            idx=pd.Series(index.to_numpy(),index=ids)
            down=leg.where(idx<0,np.nan,axis=0)
            r=v.pct_change(fill_method=None)
            self.shadow[phase]=dict(vol=volatility(r).to_numpy(),short=volatility(leg).to_numpy(),
                long=volatility(leg,120).to_numpy(),ret=v.pct_change(20,fill_method=None).to_numpy(),
                beta=(r.rolling(60).cov(idx)/idx.rolling(60).var()).to_numpy(),
                corr=down.iloc[:,0].rolling(60,min_periods=10).corr(down.iloc[:,1]).to_numpy(),
                rising=(v>v.rolling(5).mean()).to_numpy())


def correlation(a,b):
    ok=np.isfinite(a)&np.isfinite(b)
    if ok.sum()<30:
        return np.nan
    x=a[ok]-a[ok].mean()
    y=b[ok]-b[ok].mean()
    denom=np.sqrt(x.dot(x)*y.dot(y))
    return x.dot(y)/denom if denom>0 else np.nan

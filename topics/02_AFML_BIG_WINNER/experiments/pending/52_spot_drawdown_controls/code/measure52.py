"""Measure paths, recovery, paired returns, execution and exposure after each risk decision."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

import runtime52 as rt
from accounting51 import path_drawdown
from statistics51 import benchmark
from statistics50f import bootstrap_weights

FIRST_END=pd.Timestamp("2025-02-28")
SEG2_START=pd.Timestamp("2025-03-03")
EXTRA_DATES=pd.to_datetime(["2022-04-27","2022-11-01","2024-02-06"])
CONTROLS={
    "C02":["C00"],"C03":["C00"],"C04":["C00"],"C05":["C04","C03"],
    "V12":["V13"],"V14":["V13"],"VD":["V13"],"VS":["V13"],"VT":["V13"],"VE":["VT","V13"],
    "AH":["VT"],"AR":["VT"],"AI":["VT"],"AT":["VT"],"AM":["VT"],
    "W18":["W12"],"WP":["W12"],"WC":["VT"],"WR":["VT"],"WH":["WR"],
    "G02":["G01"],"G03":["G01"],"G05":["G04"],"G06":["G05"],
    "J01":["AM","J02","G05"],"J02":["G01","G05"],
    "F01":["C04"],"F02":["C04"],"F03":["C04"],"F04":["C04"],
    "F05":["F01","F07"],"F06":["F04","F07"],"F07":["C04"],
    "P00":["V13"],"P01":["P00"],"P02":["P00"],"P03":["P00"]}


def periods(z):
    return {"full":z, "seg1":z.loc[:FIRST_END], "seg2":z.loc[SEG2_START:]}


def episodes(path):
    values=path.to_numpy()
    result=[]
    peak=0
    trough=None
    for i in range(1,len(values)):
        if values[i]>=values[peak]:
            if trough is not None:
                result.append((peak,trough,i))
                trough=None
            if values[i]>values[peak]:
                peak=i
            elif i+1<len(values) and values[i+1]<values[i]:
                peak=i
        elif trough is None or values[i]<values[trough]:
            trough=i
    if trough is not None:
        result.append((peak,trough,None))
    rows=[]
    for a,b,c in sorted(result,key=lambda x:values[x[1]]/values[x[0]])[:3]:
        rows.append(dict(depth=1-values[b]/values[a],peak=path.index[a],trough=path.index[b],
            recovery=None if c is None else path.index[c],
            peak_to_trough_valuations=b-a,trough_to_recovery_valuations=None if c is None else c-b,
            underwater_calendar_days=((path.index[-1] if c is None else path.index[c])-path.index[a]).days))
    return rows


def execution_metrics(folder,stars):
    orders=pd.read_parquet(folder/"orders.parquet")
    b=orders[orders.clock.eq("buy_close")]
    plan=b.plan.to_numpy()
    quoted=b.limit_cents.notna().to_numpy()
    qty=np.floor(plan+1e-9).astype(int)
    lots=np.where(quoted,np.where(stars[b.j.to_numpy()],np.where(qty>=200,qty,0),qty//100*100),0)
    submitted=b.submitted.fillna(0).to_numpy()
    assert np.all(submitted<=lots) and np.all(b.filled.to_numpy()<=submitted)
    return dict(no_quote_CNY=np.dot(np.where(quoted,0,plan),b.reference),
                fractional_or_below_lot_CNY=np.dot(np.where(quoted,plan-lots,0),b.reference),
                lots_blocked_orders=int((quoted&(plan>0)&(lots==0)).sum()),
                budget_or_cap_unsubmitted_CNY=np.dot(lots-submitted,b.reference),
                submitted_unfilled_CNY=np.dot(submitted-b.filled,b.reference))


def account(name,phase,bench,stars):
    folder=rt.folder(name,phase)
    receipt=json.loads((folder/"receipt.json").read_text())
    d=pd.read_parquet(folder/"daily.parquet")
    d["date"]=pd.to_datetime(d.date)
    d=d.set_index("date")
    s=pd.read_parquet(folder/"sleeves.parquet")
    rs=10 if rt.spec(name).get("stagger") else 5
    for leg,mask in [("ridge",s.p<rs),("h5",s.p>=rs)]:
        sl=s[mask].groupby("i")
        d[leg+"_stock"]=d.i.map(sl.stock_value.sum())
        d[leg+"_nav"]=d.i.map(sl[["cash","earmark","receivable","stock_value"]].sum().sum(axis=1))
    if "etf_value" not in d:
        d["etf_value"]=0.
    d["stock_fraction"]=d.stock_value/d.nav
    d["fund_fraction"]=d.etf_value/d.nav
    cfile=folder/"control.parquet"
    if cfile.exists():
        ctl=pd.read_parquet(cfile).set_index("i")
        assert (pd.to_datetime(ctl.signal_date).to_numpy()<d.index.to_numpy()).all()
        d["target_eq"]=d.i.map(ctl.target_eq)
    elif name=="C02":
        reference=pd.read_parquet(next(rt.PENDING.glob("50_*/followup_r1/results/F0/M2_liq_5000000_drift_daily.parquet"))).sort_values("i")
        d["target_eq"]=(reference.stock_value/reference.nav).shift(1,fill_value=0).to_numpy()
    elif name.startswith("K"):
        d["target_eq"]=rt.spec(name)["limit"]
    else:
        # Fixed initial reserve is a money amount, not a continuing target percentage.
        d["target_eq"]=np.nan
    z=d.iloc[:-1].copy()
    ix=bench.reindex(z.index)
    assert len(d)==1391 and len(z)==1390 and ix.notna().all()
    active=z.nav.pct_change().sub(ix.pct_change()).dropna()
    path=z.nav.copy()
    path.index=path.index+pd.Timedelta(hours=15)
    path=pd.concat([pd.Series([rt.CAP],index=[z.index[0]+pd.Timedelta(hours=9,minutes=30)]),path,
                    pd.Series([d.nav.iloc[-1]],index=[d.index[-1]+pd.Timedelta(hours=9,minutes=30)])])
    draw=path_drawdown(path)
    yrs=(d.index[-1]-d.index[0]).days/365.25
    cagr=(d.nav.iloc[-1]/rt.CAP)**(1/yrs)-1
    out=dict(label=rt.spec(name)["label"],net=d.nav.iloc[-1]/rt.CAP-1,cagr=cagr,
             full_mdd=draw.depth,peak=draw.peak,trough=draw.trough,recovery=draw.recovery,
             calmar=cagr/draw.depth,active_ir=np.sqrt(252)*active.mean()/active.std(),
             relative_mdd=path_drawdown(z.nav/ix).depth,
             common_2021_2022_loss=1-z.nav.loc["2022-04-26"]/z.nav.loc["2021-02-19"],
             fees=d.fee.sum(),fill=d.matched.sum()/d.plan.sum(),trades=int(d.trades.sum()),
             minimum_commission_count=int(d.min_triggers.sum()),mean_cash=(z.cash/z.nav).mean(),
             mean_etf=z.fund_fraction.mean(),mean_ridge_stock=(z.ridge_stock/z.nav).mean(),
             mean_h5_stock=(z.h5_stock/z.nav).mean(),max_stock_accounting_error=max(receipt["stock_audit"].values()),
             **execution_metrics(folder,stars))
    details=[]
    for seg,g in periods(z).items():
        out[seg+"_mean_stock"]=g.stock_fraction.mean()
        subdraw=draw if seg=="full" else path_drawdown(g.nav)
        out[seg+"_mdd"]=subdraw.depth
        details.append({"window":seg,**subdraw._asdict()})
    annual=[]
    prior,prior_ix=rt.CAP,bench.loc[bench.index<z.index[0]].iloc[-1]
    for year,g in z.groupby(z.index.year):
        actual=g.nav.iloc[-1]/prior-1
        index_ret=ix.loc[g.index[-1]]/prior_ix-1
        annual.append(dict(year=year,net=actual,benchmark=index_ret,excess=actual-index_ret,
                           first=g.index[0],last=g.index[-1],partial=year in (2021,2026)))
        prior,prior_ix=g.nav.iloc[-1],ix.loc[g.index[-1]]
    rebounds=[]
    dates=ix.pct_change().nlargest(10).index.union(EXTRA_DATES)
    for date in dates:
        loc=z.index.get_loc(date)
        rebounds.append(dict(date=date,benchmark=ix.pct_change().loc[date],net=z.nav.pct_change().loc[date],
                        previous_stock=z.stock_fraction.iloc[loc-1],target=z.target_eq.loc[date],
                        top_ten=date in ix.pct_change().nlargest(10).index,ep45=date in EXTRA_DATES))
    responses=[]
    cuts=np.flatnonzero(z.target_eq.diff().to_numpy() < -1e-9)
    stock=z.stock_fraction.to_numpy()
    for i in cuts:
        for horizon in (1,5,10):
            end=i+horizon-1
            if end<len(z):
                responses.append(dict(decision_date=z.index[i],end=z.index[end],sessions=horizon,
                    previous_target=z.target_eq.iloc[i-1],target=z.target_eq.iloc[i],
                    stock_before=stock[i-1],stock_end=stock[end],change=stock[end]-stock[i-1]))
    months=z.nav.groupby(z.index.to_period("M")).last().pct_change().loc["2021-02":"2026-09"]
    assert len(months)==68
    return out,details,episodes(path),annual,rebounds,responses,months,d


def save(rows,file):
    df=pd.DataFrame(rows)
    if file.endswith(".parquet"):
        df.to_parquet(rt.OUT/file,index=False,compression="zstd")
    else:
        df.to_csv(rt.OUT/file,index=False)


def main():
    rt.CONFIG["arms"].update(yaml.safe_load((rt.ROOT/"parking.yaml").read_text())["arms"])
    m=rt.engine.native.load_market()
    names=list(rt.CONFIG["arms"])+[f"K{i:03d}" for i in range(40,101)]
    bench=benchmark()
    stats=[]; draws=[]; events=[]; annual=[]; rebounds=[]; responses=[]
    all_daily=[]; monthly={}
    for p in rt.CONFIG["phases"]:
        for n in names:
            key=dict(phase=p,arm=n)
            stat,ds,es,years,ups,rs,ms,d=account(n,p,bench,m.star)
            stats.append(key|stat)
            for target,source in [(draws,ds),(events,es),(annual,years),(rebounds,ups),(responses,rs)]:
                target.extend(key|row for row in source)
            monthly[p,n]=ms
            all_daily.append(d.reset_index().assign(**key))
    save(stats,"account_metrics.csv")
    save(draws,"drawdowns.csv")
    save(events,"deepest_three.csv")
    save(annual,"annual.csv")
    save(rebounds,"rebounds.csv")
    save(responses,"exposure_response.parquet")
    pd.concat(all_daily,ignore_index=True).to_parquet(rt.OUT/"daily_accounts.parquet",index=False,compression="zstd")
    metrics=pd.DataFrame(stats).set_index(["phase","arm"])
    matches=[]; paired=[]; monthly_gaps=[]
    boot=bootstrap_weights([68])
    for phase in rt.CONFIG["phases"]:
        local=metrics.loc[phase]
        fixed=local.loc[[n for n in names if n.startswith("K")]]
        for n in names:
            yearly=monthly[phase,n]
            for comp in dict.fromkeys(["C00"]+CONTROLS.get(n,[])):
                other=monthly[phase,comp]
                gap=(yearly-other).to_numpy()*10000
                ci=np.quantile(boot @ gap,[.025,.975])
                paired.append(dict(phase=phase,arm=n,control=comp,months=len(gap),
                    monthly_net_gap_bp=gap.mean(),ci_low_bp=ci[0],ci_high_bp=ci[1],
                    full_mdd_gap_pp=(local.at[n,"full_mdd"]-local.at[comp,"full_mdd"])*100,
                    cagr_gap_pp=(local.at[n,"cagr"]-local.at[comp,"cagr"])*100))
                for date,value in zip(yearly.index,gap):
                    monthly_gaps.append(dict(phase=phase,arm=n,control=comp,month=str(date),net_gap_bp=value))
            if n.startswith("K"):
                continue
            for seg in ("full","seg1","seg2"):
                col=seg+"_mean_stock"
                best=(fixed[col]-local.at[n,col]).abs().idxmin()
                gap=local.at[n,col]-local.at[best,col]
                matches.append(dict(phase=phase,arm=n,window=seg,matched=best,
                    actual=local.at[n,col],fixed_actual=local.at[best,col],gap_pp=gap*100,
                    within_half_pp=bool(abs(gap)<=.005),mdd=local.at[n,seg+"_mdd"],
                    fixed_mdd=local.at[best,seg+"_mdd"],
                    mdd_gap_pp=100*(local.at[n,seg+"_mdd"]-local.at[best,seg+"_mdd"])))
    save(matches,"exposure_matched.csv")
    save(paired,"paired.csv")
    save(monthly_gaps,"monthly_paired.csv.gz")
    print(f"{len(stats)} accounts, {len(annual)} account-years, {len(matches)} exposure matches")


if __name__=="__main__":
    main()

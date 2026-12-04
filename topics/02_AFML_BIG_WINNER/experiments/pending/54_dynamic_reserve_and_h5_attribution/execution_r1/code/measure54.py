"""Reproduce the historical measurement conventions and record all registered contrasts."""
from env54 import *
import measure52
from statistics50f import bootstrap_weights
from diagnostics53 import stock_friction
from accounting51 import path_drawdown

def inventory():
    gates={}
    for stage in ("first","corridor","transfer","combination"):
        gates.update(json.loads((OUT/(stage+"_eligibility.json")).read_text()))
    assert set(gates)==set(CFG["conditional"])
    names=list(CFG["primary"])+[n for n in CFG["conditional"] if gates[n]["status"]=="ELIGIBLE"]
    receipts=[]
    for n,g in gates.items():
        evidence={k:v for k,v in g.items() if k not in {"status","gate","direct_control","reason"}}
        for ph in (0,1):
            path=folder(n,ph)/"receipt.json"
            assert (n in names)==path.is_file()
            receipts.append(dict(arm=n,phase=ph,control=g["direct_control"],gate=g["gate"],decision=g["status"],
                status="EXECUTED" if path.exists() else g["status"],reason=g["reason"],
                detail=json.dumps(evidence,sort_keys=True),receipt=digest(path) if path.exists() else None))
    return names,receipts

def bench_open():
    path=next(ROOT.parent.glob("36_*/private/net_excess_20261116/H00300.CSI.json"))
    obj=json.loads(path.read_text())["data"]
    g=pd.DataFrame(obj["items"],columns=obj["fields"]).set_index("trade_date")
    return float(g.at[DAYS[B].strftime("%Y%m%d"),"open"])

def account(n,ph,bench,stars):
    d=read(n,ph,"daily").copy()
    d.index=pd.to_datetime(d.pop("date"));s=read(n,ph,"sleeves")
    rs=10 if n.startswith(("TEN_","R10_")) else 5
    for name,part in (("ridge",s[s.p<rs]),("h5",s[s.p>=rs])):
        d[name+"_stock"]=d.i.map(part.groupby("i").stock_value.sum())
    d["stock_fraction"]=d.stock_value/d.nav
    d["fund_fraction"]=d.get("etf_value",0)/d.nav
    ordinary=d.iloc[:-1];z=ordinary.nav.copy()
    z.index=z.index+pd.Timedelta(hours=15)
    path=pd.concat([pd.Series([CAP],index=[DATES[0]+pd.Timedelta(hours=9,minutes=30)]),z,
                    pd.Series([d.nav.iloc[-1]],index=[DATES[-1]+pd.Timedelta(hours=9,minutes=30)])])
    full=path_drawdown(path);net=path.iloc[-1]/CAP-1
    cagr=(1+net)**(365.25/(DATES[-1]-DATES[0]).days)-1
    receipt=json.loads((folder(n,ph)/"receipt.json").read_text())
    metrics=dict(net=net,cagr=cagr,full_mdd=full.depth,peak=full.peak,trough=full.trough,recovery=full.recovery,
                 calmar=cagr/full.depth,fees=d.fee.sum(),fill=d.matched.sum()/d.plan.sum(),trades=int(d.trades.sum()),
                 minimum_commission_count=int(d.min_triggers.sum()),full_mean_stock=ordinary.stock_fraction.mean(),
                 mean_ridge_stock=(ordinary.ridge_stock/ordinary.nav).mean(),mean_h5_stock=(ordinary.h5_stock/ordinary.nav).mean(),
                 mean_cash=(ordinary.cash/ordinary.nav).mean(),mean_etf=ordinary.fund_fraction.mean(),
                 max_stock_accounting_error=max(receipt["stock_audit"].values()),**measure52.execution_metrics(folder(n,ph),stars))
    for k,g in (("seg1",ordinary.loc[:DAYS[MID]]),("seg2",ordinary.loc[DAYS[MID+1]:])):
        metrics[k+"_mdd"]=path_drawdown(g.nav).depth
    draws=[dict(window=k,**(full if k=="full" else path_drawdown(g.nav))._asdict()) for k,g in measure52.periods(ordinary).items()]
    years=[];prior=CAP;ib=bench.at[DAYS[A-1]]
    for year,g in ordinary.groupby(ordinary.index.year):
        ri=bench[g.index[-1]]/ib-1;rn=g.nav.iloc[-1]/prior-1
        years.append(dict(year=year,net=rn,benchmark=ri,excess=rn-ri,first=g.index[0],last=g.index[-1],partial=year in (2021,2026)))
        prior=g.nav.iloc[-1];ib=bench[g.index[-1]]
    ctl=folder(n,ph)/"control.parquet"
    if ctl.exists():
        t=pd.read_parquet(ctl); assert (pd.to_datetime(t.signal_date).to_numpy()<DAYS[t.i].to_numpy()).all()
    months=ordinary.nav.groupby(ordinary.index.to_period("M")).last().pct_change().loc["2021-02":"2026-09"]
    return metrics,draws,measure52.episodes(path),years,months,d

def main():
    new,gates=inventory();csv("conditional_items",gates)
    names=list(dict.fromkeys(["P_LEG","P_SLEEVE",*new,"P00","C04","V13",*CFG["statistics"]["ten_external_pairs"]["references"]]))
    rt.folder=folder
    rt.CONFIG["arms"].update(yaml.safe_load((rt.ROOT/"parking.yaml").read_text())["arms"])
    rt.CONFIG["arms"].update({n:dict(label=n,stagger=n.startswith(("TEN_","R10_"))) for n in names if n not in rt.CONFIG["arms"]})
    bench=benchmark();bo=bench_open(); stars=rt.engine.native.load_market().star
    anchor=DAYS[A-1]; bench0=bench.loc[anchor]
    windows=pd.read_csv(EP53/"execution_r1/results/common_windows.csv",usecols=["window","start","end"]).drop_duplicates()
    selected=pd.read_csv(OUT/"diagnostics/D4_selected_episodes.csv")
    stats=[];segments=[];annual=[];deep=[];common=[];sale=[];frictions=[];daily=[];monthly={}
    for ph in (0,1):
        for n in names:
            key=dict(phase=ph,arm=n)
            s,draw,ep,ys,ms,d=account(n,ph,bench,stars)
            assert list(d.index)==list(DATES)
            nav=pd.concat([pd.Series([CAP],index=[anchor]),d.nav])
            draw_frac=1-nav/nav.cummax()
            ui=float(np.sqrt(draw_frac.pow(2).mean()))
            friction=stock_friction(read(n,ph,"sleeves"),read(n,ph,"stock_daily") if (folder(n,ph)/"stock_daily.parquet").exists() else read(n,ph,"daily"),read(n,ph,"orders"))
            frictions.append(key|friction)
            s.update(terminal_nav=d.nav.iloc[-1],net_pnl_cny=d.nav.iloc[-1]-CAP,ulcer_index=ui,
                     benchmark_net=bo/bench0-1,excess=s["net"]-(bo/bench0-1))
            stats.append(key|s);deep.extend(key|row for row in ep)
            for row in ys:
                year=int(row["year"]); first,last=row["first"],row["last"]
                prior=nav[nav.index<first].index[-1];series=nav.loc[prior:last]
                dd=path_drawdown(series)
                g=d.loc[first:last]
                period_years=max(1,(last-prior).days)/365.25
                annual.append(key|row|dict(mdd=dd.depth,peak=dd.peak,trough=dd.trough,recovery=dd.recovery,
                    ulcer_index=np.sqrt((1-series/series.cummax()).pow(2).mean()),calmar=((series.iloc[-1]/series.iloc[0])**(1/period_years)-1)/dd.depth if dd.depth else np.nan,
                    stock_fraction=g.stock_fraction.mean(),fees=g.fee.sum(),fill=g.matched.sum()/g.plan.sum() if g.plan.sum() else np.nan))
            for row in draw:
                period=row["window"];start,end={"seg1":(A,MID),"seg2":(MID+1,B-1),"full":(A,B)}[period]
                base=CAP if start==A else d.nav.at[DAYS[start-1]]
                g=d.loc[DAYS[start]:DAYS[end]]
                bench_ret=(bo if end==B else bench.at[DAYS[end]])/bench.at[DAYS[start-1]]-1
                net=g.nav.iloc[-1]/base-1
                series=nav if period=="full" else g.nav
                elapsed=(DAYS[end]-DAYS[start-1]).days/365.25
                segments.append(key|row|dict(net=net,benchmark=bench_ret,excess=net-bench_ret,
                    ulcer_index=np.sqrt((1-series/series.cummax()).pow(2).mean()),calmar=((1+net)**(1/elapsed)-1)/row["depth"] if row["depth"] else np.nan,
                    fees=g.fee.sum(),fill=g.matched.sum()/g.plan.sum(),stock_fraction=g.loc[:DAYS[B-1]].stock_fraction.mean()))
            for label,sx,ex in windows.itertuples(index=False,name=None):
                a,b=map(pd.Timestamp,(sx,ex));v=nav.loc[a:b]
                j=DAYS.get_loc(b);k=j+5;follow=k<=B-1
                idx_ret=bench[b]/bench[a]-1;net=v.iloc[-1]/v.iloc[0]-1
                common.append(key|dict(window=label,start=a,end=b,net=net,benchmark=idx_ret,excess=net-idx_ret,
                    mdd=(1-v/v.cummax()).max(),stock=d.loc[(d.index>a)&(d.index<=b),"stock_fraction"].mean(),
                    rebound_end=DAYS[k] if follow else None,rebound_status="COMPLETE" if follow else "RIGHT_CENSORED",
                    rebound_net=nav[DAYS[k]]/nav[b]-1 if follow else np.nan,
                    rebound_index=bench[DAYS[k]]/bench[b]-1 if follow else np.nan))
            if n in {"POSTSALE","P00","V13","C04"}:
                for row in selected[selected.phase.eq(ph)].itertuples():
                    i=row.session;end=i+5;rb=end+5
                    sale.append(key|dict(date=DAYS[i],episode_start=DAYS[row.episode_start],extra_cents=row.extra_cents,
                        stock_on_date=d.stock_fraction[DAYS[i]],stock_mean=d.stock_fraction.loc[DAYS[i+1]:DAYS[end]].mean(),
                        net_5d=nav[DAYS[end]]/nav[DAYS[i]]-1,index_5d=row.index_5d,
                        next5_net=nav[DAYS[rb]]/nav[DAYS[end]]-1 if rb<B else None,
                        next5_index=bench[DAYS[rb]]/bench[DAYS[end]]-1 if rb<B else None,
                        follow_status="COMPLETE" if rb<B else "RIGHT_CENSORED"))
            monthly[ph,n]=ms; daily.append(d.reset_index().assign(**key))
    for name,rows in [("account_metrics",stats),("segments",segments),("annual",annual),("deepest_drawdowns",deep),
                      ("market_windows",common),("D4_postsale_windows",sale),("stock_friction",frictions)]:csv(name,rows)
    parquet("daily_accounts",pd.concat(daily,ignore_index=True))
    metrics=pd.DataFrame(stats).set_index(["arm","phase"])
    spread=metrics.xs(0,level="phase").select_dtypes("number")-metrics.xs(1,level="phase").select_dtypes("number")
    csv("phase_spread_p0_minus_p1",spread.reset_index())
    pairs=[("primary",n,"P_LEG") for n in CFG["primary"]]+[("factorial",a,b) for a,b in CFG["other_primary_pairs"]]
    for n in new:
        if n in CFG["conditional"]:
            c=CFG["conditional"][n]
            for b in [c["control"],*c.get("references",[]),*([c["additional_control"]] if "additional_control" in c else [])]:
                pairs.append(("conditional",n,b))
        if n.startswith("TEN_"):
            pairs.extend(("external",n,b) for b in CFG["statistics"]["ten_external_pairs"]["references"])
    results=[];monthrows=[];gaps=[]
    w=bootstrap_weights([68]); sg=pd.DataFrame(segments).set_index(["arm","phase","window"])
    for category,n,b in pairs:
        for ph in (0,1):
            key=dict(category=category,candidate=n,control=b,phase=ph)
            am,bm=monthly[ph,n],monthly[ph,b];assert len(am)==68 and am.index.equals(bm.index)
            gap=(am-bm)*10000;assert gap.notna().all()
            lo,hi=np.quantile(w @ gap.to_numpy(),[.025,.975])
            row=key|dict(months=len(gap),mean_monthly_bp=gap.mean(),low_bp=lo,high_bp=hi)
            for period in ("full","seg1","seg2"):
                u,v=sg.loc[n,ph,period],sg.loc[b,ph,period]
                row[period+"_net_gap_pp"]=100*(u.net-v.net);row[period+"_mdd_gap_pp"]=100*(u.depth-v.depth)
            results.append(row)
            monthrows.extend(key|dict(month=str(m),candidate_net=am[m],control_net=bm[m],gap_bp=val) for m,val in gap.items())
    csv("paired",results);csv("monthly_paired",monthrows)
    for label,terms in [("refund_split",CFG["interaction"]),("cap_bond",CFG["statistics"]["ten_cap_bond_interaction"])]:
        if all(n in names for n in terms["plus"]+terms["minus"]):
            for ph in (0,1):
                value=sum(metrics.at[(n,ph),"net_pnl_cny"] for n in terms["plus"])-sum(metrics.at[(n,ph),"net_pnl_cny"] for n in terms["minus"])
                gaps.append(dict(interaction=label,phase=ph,pnl_cny=value,return_pp=value/CAP*100))
    csv("interactions",gaps)
    print(len(stats),"accounts including references;",len(results),"contrasts;",len(monthrows),"paired months",flush=True)
if __name__=="__main__": main()

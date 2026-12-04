"""Trace requests, sleeve concentration, transfer-neutral leg P&L, and actual ETF liquidity."""
from env54 import *
from measure54 import inventory

def process(arm,phase):
    key=dict(arm=arm,phase=phase);rs=10 if arm.startswith("TEN_") else 5
    f=lambda k:read(arm,phase,k)
    ss=f("sleeves");ss["leg"]=np.where(ss.p<rs,"ridge","h5");ss["local"]=np.where(ss.p<rs,ss.p,ss.p-rs)
    sw=seats(rs,phase);ss["seats"]=[sw[l][s] for l,s in zip(ss.leg,ss.local)]
    ss["base"]=ss.cash+ss.stock_value+ss.earmark+ss.receivable
    lk=f("parking_locks");own=lk.dropna(subset=["sleeve"]).groupby(["i","leg","sleeve"]).cents.sum()
    ss=ss.join((own/100).rename("owned"),on=["i","leg","local"]);ss["owned"]=ss.owned.fillna(0)
    ss["equity"]=ss.base+ss.owned
    ss["prior"]=ss.groupby("p",sort=False).equity.shift()
    for l,v in (("ridge",3500000),("h5",1500000)):
        first=(ss.i==A)&(ss.leg==l)
        ss.loc[first,"prior"]=v*ss.loc[first,"seats"]/sum(sw[l])
    legs=ss.groupby(["i","leg"])[["equity","earmark","stock_value"]].sum()
    left=lk[lk.sleeve.isna()].groupby(["i","leg"]).cents.sum()/100
    legs["unassigned_sleeve"]=left.reindex(legs.index,fill_value=0);legs["equity"]+=legs.unassigned_sleeve
    ss=ss.join(legs.equity.rename("leg_equity"),on=["i","leg"]);ss["share"]=ss.equity/ss.leg_equity
    ss["normalized"]=ss.share*ss.leg.map({k:sum(v) for k,v in sw.items()})/ss.seats
    concentration=ss.groupby(["i","leg"]).agg(max_sleeve=("equity","max"),min_sleeve=("equity","min"),heaviest_share=("share","max"),max_normalized=("normalized","max"))
    concentration["max_to_min"]=concentration.max_sleeve/concentration.min_sleeve.where(concentration.min_sleeve>0)
    req=f("parking_requests").set_index("request_id",verify_integrity=True)
    dep=f("parking_deposits");ass=f("parking_assignments");pay=f("parking_payments");cens=f("parking_censored")
    for col,tab in (("deposited",dep),("assigned",ass),("paid_on_day",pay[pay.wait==0]),("paid_by_terminal",pay),("censored",cens)):
        req[col]=req.index.map(tab.groupby("request_id").cents.sum()).fillna(0).astype("int64")
    assert (req.assigned==req.paid_by_terminal+req.censored).all()
    req["deposit_gap_cents"]=req.request.clip(lower=0)-req.deposited
    refund=(-req.request).clip(lower=0)
    req["unassigned_requested_cents"]=refund-req.assigned
    req["same_day_request_fraction"]=req.paid_on_day/refund.where(refund>0)
    req["cumulative_request_fraction"]=req.paid_by_terminal/refund.where(refund>0)
    req["date"]=DAYS[req.i]
    assert min(req.deposit_gap_cents.min(),req.unassigned_requested_cents.min())>=0
    balance=f("parking_balances").set_index("i")
    tr=folder(arm,phase)/"corridor_transfers.parquet"
    native=pd.read_parquet(tr) if tr.exists() else pd.DataFrame(columns=["i","p","event","cents"])
    it=folder(arm,phase)/"internal_transfers.parquet"
    if it.exists(): native=pd.concat([native,pd.read_parquet(it)],ignore_index=True)
    native["leg"]=np.where(native.p<rs,"ridge","h5")
    native["net"]=np.where(native.event=="released",native.cents,-native.cents)
    nat=native.groupby(["i","leg"]).net.sum().reindex(legs.index,fill_value=0)/100
    earmark=legs.earmark.groupby(level="leg").diff().fillna(legs.earmark)
    cross=nat.astype(float)+earmark
    assert cross.groupby("i").sum().abs().max()<0.005
    external=(ass.groupby(["assigned_session","leg"]).cents.sum().rename_axis(["i","leg"]).reindex(legs.index,fill_value=0)-
              dep.groupby(["i","leg"]).cents.sum().reindex(legs.index,fill_value=0))/100
    legs["cross_leg_net"]=cross
    legs["reserve_net"]=external
    external=external.astype(float)
    legs["net_flow"]=(external+cross).groupby("leg").cumsum()
    initial={"ridge":3500000,"h5":1500000}
    legs["pnl"]=legs.equity-legs.net_flow-legs.index.get_level_values("leg").map(initial)
    cash=balance[["ridge","h5"]].sum(axis=1)/100
    reserveflow=-external.groupby("i").sum().cumsum()
    rlegs=pd.DataFrame(dict(equity=cash,stock_value=0,net_flow=reserveflow,pnl=cash-reserveflow))
    nv=f("daily").set_index("i").nav
    residual=nv-(CAP+legs.pnl.groupby("i").sum()+rlegs.pnl)
    assert residual.abs().max()<.005,(arm,phase,residual.abs().max())
    legs=legs.reset_index()
    cuts=pd.concat([legs,pd.DataFrame(rlegs).reset_index().assign(leg="reserve")],ignore_index=True)
    cuts=cuts[cuts.i.isin(CUTS)].assign(date=lambda t:DAYS[t.i],**key)
    credits=pay.groupby(["paid_session","leg","paid_sleeve"]).cents.sum().rename("paid_cents").reset_index()
    credits=credits.merge(ss[["i","leg","local","prior"]],left_on=["paid_session","leg","paid_sleeve"],right_on=["i","leg","local"],validate="1:1")
    credits["date"]=DAYS[credits.i];credits["credit_to_prior"]=(credits.paid_cents/100)/credits.prior.where(credits.prior>0)
    summary=[]
    for l in [*LEGS,"all"]:
        grp=pay if l=="all" else pay[pay.leg==l]
        end=cens if l=="all" else cens[cens.leg==l]
        g=credits if l=="all" else credits[credits.leg==l]
        c=concentration.reset_index();c=c[c.i<B]
        if l!="all":c=c[c.leg==l]
        summary.append(key|dict(leg=l,max_credit_cny=g.paid_cents.max()/100,max_credit_to_prior=g.credit_to_prior.max(),
            paid_cny=grp.cents.sum()/100,weighted_wait=np.average(grp.wait,weights=grp.cents) if len(grp) else np.nan,
            max_paid_wait=grp.wait.max(),censored_cny=end.cents.sum()/100,
            weighted_censored_age=np.average(end.age,weights=end.cents) if end.cents.sum() else np.nan,max_censored_age=end.age.max(),
            mean_heaviest_share=c.heaviest_share.mean(),mean_heaviest_normalized=c.max_normalized.mean(),
            max_sleeve_ratio=c.max_to_min.max(),zero_min_sessions=int(c.min_sleeve.eq(0).sum())))
    fund=[]
    if (folder(arm,phase)/"treasury_events.parquet").exists():
        treasury=f("treasury");events=f("treasury_events")
        fund.append(key|dict(code=treasury.code.iloc[0],fund_net_pnl_cny=rlegs.pnl.iloc[-1],fund_fee_cny=treasury.fee_cents.sum()/100,
            dividends_paid_cny=treasury.paid_cents.sum()/100,unliquidated_request_cny=treasury.unliquidated_cents.sum()/100,
            dates_unliquidated=treasury.unliquidated_cents.gt(0).sum(),max_unliquidated_cny=treasury.unliquidated_cents.max()/100,
            dividend_records=len(events[events.event=="record"]),order_count=len(f("treasury_orders"))))
    return summary,cuts,req.reset_index().assign(**key),ss.assign(**key),credits.assign(**key),fund

def main():
    names,_=inventory();tables=[[] for _ in range(6)]
    for arm in [*names,"P_LEG","P_SLEEVE"]:
        for ph in (0,1):
            for output,part in zip(tables,process(arm,ph)):
                if isinstance(part,list): output.extend(part)
                else:output.append(part)
    summary,cuts,req,sleeves,credits,fund=tables
    csv("funding_metrics",summary);csv("leg_pnl",pd.concat(cuts));csv("fund_outcomes",fund)
    for name,tab in [("request_outcomes",req),("sleeve_concentration",sleeves),("daily_credits",credits)]:parquet(name,pd.concat(tab,ignore_index=True))
    print("funding checked",len(cuts),"accounts",flush=True)
if __name__=="__main__": main()

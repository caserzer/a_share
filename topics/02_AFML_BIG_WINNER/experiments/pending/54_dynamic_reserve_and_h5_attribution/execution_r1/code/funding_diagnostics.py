from env54 import *
from contract54 import donor_capacity, internal_tranche
from gates54 import FundingDay, sale_cash_gate, sale_cash_evidence

def d4():
    index=benchmark().reindex(DAYS)
    table=[]; episodes=[]; byphase={}; bysleeve=[]
    for ph in (0,1):
        t=read("P00",ph,"treasury").set_index("i");bud=read("P00",ph,"budgets").set_index(["i","p"])
        d=read("P00",ph,"daily").set_index("i")
        baskets=pd.read_parquet(OUT/"D3_rotations.parquet").query("phase==@ph").set_index(["i","leg"])
        days=[]; head=None
        for i in range(A,B):
            r=t.loc[i];req=int(r.requested_cents);dep=max(0,int(r.to_fund_cents))
            slots=active(i,5,ph)
            sold=[];free=[]
            for leg,local in slots.items():
                x=bud.loc[i,local+(5 if leg=="h5" else 0)]
                sold.append(max(0,int(x.confirmed_cents-x.before_budget_cents)))
                free.append(max(0,int(x.confirmed_cents)))
                bysleeve.append(dict(phase=ph,i=i,leg=leg,sleeve=local,post_sale_free_cents=free[-1],net_sale_cents=sold[-1],
                                     basket_return=baskets.at[(i,leg),"ret"]))
            ret=float(index.iat[i+5]/index.iat[i]-1) if i+5<B else None
            rebound=float(index.iat[i+10]/index.iat[i+5]-1) if i+10<B else None
            day=FundingDay(i,req,dep,tuple(sold),tuple(free),ret);days.append(day)
            head=(head if head is not None else i) if req>0 else None
            table.append(dict(phase=ph,i=i,date=DAYS[i],episode_start=head,episode_age=i-head if head is not None else None,
                request=req,pre_deposited=dep,gap=max(req-dep,0),net_sold=sum(sold),free=sum(free),
                extra=min(max(req-dep,0),sum(min(x,y) for x,y in zip(sold,free))),reserve_cny=r.reserve_cash,
                stock_weight=d.at[i,"stock_value"]/d.at[i,"nav"],index_5d=ret,index_next_5d=rebound))
        byphase[ph]=days
        n,chosen=sale_cash_evidence(days)
        for start,i,amount in chosen:
            episodes.append(dict(phase=ph,episode_start=start,session=i,date=DAYS[i],extra_cents=amount,
                                 index_5d=index.iat[i+5]/index.iat[i]-1,evaluable_episodes=n))
    frame=pd.DataFrame(table);parquet("D4_daily",frame);parquet("D4_sleeves",bysleeve);csv("D4_selected_episodes",episodes)
    csv("D4_all_episodes",frame.dropna(subset=["episode_start"]).groupby(["phase","episode_start"]).agg(
        last=("i","max"),length=("i","size"),first_date=("date","min"),last_date=("date","max"),
        requested=("request","sum"),actual=("pre_deposited","sum"),incremental=("extra","sum")).reset_index())
    return sale_cash_gate(byphase)

def d5():
    rows=[]
    for ph in (0,1):
        for name in ("P_LEG","C04","R5_CASH","R10_MIX"):
            rs=10 if name.startswith("R10_") else 5
            sw=seats(rs,ph);s=read(name,ph,"sleeves");b=read(name,ph,"budgets").set_index(["i","p"])
            val=s.assign(value=s.cash+s.receivable+s.earmark+s.stock_value).pivot(index="i",columns="p",values="value")
            cash=s.pivot(index="i",columns="p",values="cash")
            earmark=s.pivot(index="i",columns="p",values="earmark").diff().fillna(0)
            size=1. if name=="P_LEG" else 0.8
            initial=np.array([*ep53.allocate_cents(cents(3500000*size),sw["ridge"]),*ep53.allocate_cents(cents(1500000*size),sw["h5"])])/100
            payments=dep={}; leglocks={}; requests={}; transfers={}
            if name=="P_LEG":
                requests=read(name,ph,"parking_requests").set_index("i").request.to_dict()
                dep=read(name,ph,"parking_deposits").groupby(["i","leg","sleeve"]).cents.sum().to_dict()
                payments=read(name,ph,"parking_payments").groupby(["paid_session","leg","paid_sleeve"]).cents.sum().to_dict()
                l=read(name,ph,"parking_locks");assert l.sleeve.isna().all()
                leglocks=l.groupby(["i","leg"]).cents.sum().to_dict()
            else:
                transfers=read(name,ph,"transfers").groupby(["i","p","event"]).cents.sum().to_dict()
            for i in range(A,B):
                prev=val.loc[i-1].to_numpy() if i>A else initial
                yesterday=cash.loc[i-1].to_numpy() if i>A else initial
                for leg,local in active(i,rs,ph).items():
                    off=0 if leg=="ridge" else rs;p=off+local;weights=sw[leg]
                    v=tuple(cents(q) for q in prev[off:off+len(weights)])
                    locked=int(leglocks.get((i-1,leg),0)); total=sum(v)+locked
                    req=int(requests.get(i,0)); cr=int(payments.get((i,leg,local),0));dr=int(dep.get((i,leg,local),0))
                    free=max(0,int(np.floor(yesterday[p]*100+1e-7)))+cr
                    room=donor_capacity(v[local],total,weights[local],sum(weights),free)
                    cross=int(transfers.get((i,p,"withheld"),0));post=int(b.at[(i,p),"confirmed_cents"])
                    natural=i>=A+(10 if leg=="ridge" else 5)
                    intra=internal_tranche(v,weights,local,post,locked,prior_day_debits=dr+cross) if natural else (0,)*len(weights)
                    rows.append(dict(arm=name,phase=ph,i=i,date=DAYS[i],leg=leg,sleeve=local,prior_equity=v[local],
                        seat_weight=weights[local],prior_per_seat=v[local]/weights[local],leg_mean_per_seat=total/sum(weights),
                        prior_leg_claims=locked,request=req,reserve_in=dr,reserve_out=cr,native_withheld=cross,
                        native_released=transfers.get((i,p,"released"),0),opening_available=free,post_sale_available=post,
                        donor_capacity=room,intra_fundable=sum(intra),natural_expiry=natural,
                        own_pnl_cny=val.at[i,p]-prev[p]-earmark.at[i,p]-(cr-dr+transfers.get((i,p,"released"),0)-cross)/100))
    f=pd.DataFrame(rows);parquet("D5_rotations",f)
    sums=f.assign(donor_hit=(f.request>0)&(f.donor_capacity>0),intra_hit=f.intra_fundable>0).groupby(["arm","phase","leg"]).agg(
        rotations=("i","size"),donor_opportunities=("donor_hit","sum"),internal_opportunities=("intra_hit","sum"),
        paid_to_reserve=("reserve_in","sum"),received_from_reserve=("reserve_out","sum"),fundable_internal=("intra_fundable","sum")).reset_index()
    csv("D5_summary",sums)
    s=sums[sums.arm=="P_LEG"].groupby("phase")[["donor_opportunities","internal_opportunities"]].sum()
    return {k:"ELIGIBLE" if (s[v]>0).all() else "GATE_NOT_MET" for k,v in
            (("donor_opportunity","donor_opportunities"),("internal_opportunity","internal_opportunities"))}

if __name__=="__main__":
    status=d5();status["sale_cash"]=d4();jsonout(OUT/"D45_gates.json",status)

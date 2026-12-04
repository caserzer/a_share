"""FIFO ownership and actual buy-lot matching at the three registered valuation cuts."""
from collections import defaultdict
from env54 import *

def lots(name, ph, market):
    flows=read(name,ph,"flows")
    actions=read(name,ph,"actions")
    flows_by={i:g for i,g in flows.groupby("i")}
    actions_by={i:g for i,g in actions.groupby("i")}
    sleeves=read(name,ph,"sleeves")
    deposits=read(name,ph,"parking_deposits")
    payments=read(name,ph,"parking_payments")
    budgets=read(name,ph,"budgets")
    buy=flows.loc[flows.shares>0].assign(principal=lambda x:x.shares*x.price)
    per=buy.groupby(["i","p"]).agg(buy_cny=("principal","sum"),buy_fees=("fee","sum"),names=("j","size"))
    trace=payments.assign(i=payments.paid_session,p=payments.paid_sleeve+(payments.leg=="h5")*5)
    trace=trace.merge(budgets,on=["i","p"],validate="m:1").join(per,on=["i","p"])
    trace["arm"],trace["phase"]=name,ph
    trace["buy_cny"]=trace.buy_cny.fillna(0)
    inventory,records=defaultdict(list),{}
    batches,output,audits=[],[],[]
    for i in range(A,B+1):
        ev=actions_by.get(i)
        if ev is not None:
            for row in ev.itertuples():
                p,j,k=row.p,row.j,row.kind
                if k in {"payment","listed","conversion_in"}:
                    continue
                if k=="conversion_out":
                    owners=[lot for lot in inventory[p,j] if lot["qty"]]
                    new=market.conversions[i][1]
                    received=int(ev.loc[(ev.p==p)&(ev.j==new)&(ev.kind=="conversion_in"),"value"].sum())
                    for lot,n in zip(owners,ep53.allocate_cents(received,[l["qty"] for l in owners])):
                        lot.update(qty=n,mark_j=new)
                        inventory[p,new].append(lot)
                    inventory[p,j]=[]
                    continue
                rec=[r for jj,r,div,pay,ratio,listing in market.actions[i]
                     if jj==j and (div if k=="entitlement" else ratio)]
                assert len(rec)==1 and k in {"entitlement","share_entitlement"}
                owners=records[rec[0],p,j]
                weights=[n for lot,n in owners]
                if k=="entitlement":
                    for lot,n in owners:
                        lot["dividend"]+=row.value*n/sum(weights)
                else:
                    for (lot,n),add in zip(owners,ep53.allocate_cents(int(row.value),weights)):
                        lot["pending"]+=add
            for row in ev.loc[ev.kind=="listed"].itertuples():
                left=int(row.value)
                for lot in inventory[row.p,row.j]:
                    n=min(left,lot["pending"])
                    lot["qty"]+=n
                    lot["pending"]-=n
                    left-=n
                assert left==0
        if i in flows_by:
            for f in flows_by[i].itertuples():
                if f.shares>0:
                    lot=dict(entry=i,sleeve=f.p,leg="ridge" if f.p<5 else "h5",instrument=market.symbols[f.j],
                             purchased=int(f.shares),qty=int(f.shares),pending=0,mark_j=f.j,
                             gross=f.price*f.shares,buy_fee=f.fee,sell_fees=0.,sales_net=0.,dividend=0.)
                    inventory[f.p,f.j].append(lot)
                    batches.append(lot)
                else:
                    left=-int(f.shares)
                    for lot in inventory[f.p,f.j]:
                        n=min(left,lot["qty"])
                        fee=f.fee*n/-f.shares
                        lot["qty"]-=n
                        lot["sell_fees"]+=fee
                        lot["sales_net"]+=n*f.price-fee
                        left-=n
                        if not left: break
                    assert left==0
        for j in market.records[i]:
            for p in range(10):
                records[i,p,j]=[(lot,lot["qty"]) for lot in inventory[p,j] if lot["qty"]]
        if i not in CUTS: continue
        marks=market.op[i] if i==B else market.cl[i]
        snapshot=pd.DataFrame(batches).copy()
        units=snapshot.qty+snapshot.pending
        snapshot["mark_cny"]=np.where(units==0,0.,units*marks[snapshot.mark_j])
        assert snapshot.mark_cny.notna().all()
        snapshot["pnl"]=snapshot.sales_net+snapshot.dividend+snapshot.mark_cny-snapshot.gross-snapshot.buy_fee
        snapshot["cut"],snapshot["phase"],snapshot["arm"]=str(DAYS[i].date()),ph,name
        s=sleeves[sleeves.i==i]
        for leg,initial in (("ridge",3500000),("h5",1500000)):
            end=s.loc[(s.p<5)==(leg=="ridge"),["cash","earmark","receivable","stock_value"]].sum().sum()
            into=payments.loc[(payments.leg==leg)&(payments.paid_session<=i),"cents"].sum()/100
            out=deposits.loc[(deposits.leg==leg)&(deposits.i<=i),"cents"].sum()/100
            actual=end-initial-into+out
            earned=snapshot.loc[snapshot.leg==leg,"pnl"].sum()
            assert abs(actual-earned)<0.005,(name,ph,i,leg,actual-earned)
            audits.append(dict(arm=name,phase=ph,cut=str(DAYS[i].date()),leg=leg,pnl=earned,leg_pnl=actual,
                               unassigned_pnl=actual-earned,unpriced=0))
        nav=read(name,ph,"daily").set_index("i").at[i,"nav"]
        assert abs(CAP+snapshot.pnl.sum()-nav)<0.005
        output.append(snapshot)
    return pd.concat(output),audits,trace

def main():
    m=rt.engine.native.load_market()
    books,audit,trace=[],[],[]
    for name in ("P_LEG","P_SLEEVE"):
        for ph in (0,1):
            f,a,t=lots(name,ph,m);books.append(f);audit.extend(a);trace.append(t)
    f=pd.concat(books,ignore_index=True)
    parquet("D1_lots",f);csv("D1_reconciliation",audit);parquet("D1_refund_to_buy_budget",pd.concat(trace))
    key=["phase","cut","leg","sleeve","instrument","entry"]
    cols=["purchased","gross","buy_fee","pnl","dividend","sell_fees","sales_net","mark_cny"]
    def side(n): return f[f.arm==n][key+cols]
    pairs=side("P_SLEEVE").merge(side("P_LEG"),on=key,how="outer",suffixes=("_split","_whole"),validate="1:1",indicator=True)
    pairs["match"]=np.select([pairs._merge=="left_only",pairs._merge=="right_only",pairs.purchased_split==pairs.purchased_whole],
                             ["split_only","whole_only","equal_shares"],default="different_shares")
    pairs["pnl_gap"]=pairs.pnl_split.fillna(0)-pairs.pnl_whole.fillna(0)
    pairs["entry_month"]=DAYS[pairs.entry].strftime("%Y-%m")
    parquet("D1_matched_lots",pairs.drop(columns="_merge"))
    group=["phase","cut","leg"]
    for k,label in [("instrument","stocks"),("entry_month","months"),("match","matched_groups")]:
        csv("D1_"+label,pairs.groupby(group+[k]).pnl_gap.agg(["sum","size"]).reset_index())
    rows=[]
    for key,g in pairs.groupby(group):
        months=g.groupby("entry_month").pnl_gap.sum().sort_index()
        top=months.abs().idxmax()
        rows.append(dict(zip(group,key))|dict(gap=g.pnl_gap.sum(),largest_month=top,largest_month_gap=months[top],
                                             excluding_largest=g.pnl_gap.sum()-months[top]))
    csv("D1_sensitivity",rows)

if __name__=="__main__": main()

"""Show actual stock activity on ETF liquidation-shortfall days relative to the signed cash-only comparator."""
from env54 import *
def main():
    rows=[]
    for n,control in [("TEN_BOND","TEN_CORRIDOR"),("TEN_CREDIT","TEN_CORRIDOR"),("TEN_CAP_BOND","TEN_CAP")]:
        for ph in (0,1):
            ft=read(n,ph,"treasury").set_index("i")
            keys=ft.index[ft.unliquidated_cents>0]
            def buys(arm):
                orders=read(arm,ph,"flows");b=orders[orders.shares>0].assign(cny=lambda x:x.shares*x.price)
                return b.groupby(["i","j"]).cny.sum()
            a,b=buys(n),buys(control)
            nav1=read(n,ph,"daily").set_index("i");nav0=read(control,ph,"daily").set_index("i")
            for i in keys:
                a1=a.get(i,pd.Series(dtype=float));a0=b.get(i,pd.Series(dtype=float))
                diff=a1.sub(a0,fill_value=0);k=i+5
                rows.append(dict(candidate=n,control=control,phase=ph,i=i,date=DAYS[i],unliquidated_cents=int(ft.at[i,"unliquidated_cents"]),
                           candidate_bought_cny=a1.sum(),control_bought_cny=a0.sum(),lower_stock_buys_cny=-diff.clip(upper=0).sum(),
                           higher_stock_buys_cny=diff.clip(lower=0).sum(),control_only_names=len(a0.index.difference(a1.index)),
                           candidate_only_names=len(a1.index.difference(a0.index)),candidate_weight=nav1.at[i,"stock_value"]/nav1.at[i,"nav"],
                           control_weight=nav0.at[i,"stock_value"]/nav0.at[i,"nav"],next5_net_gap=(nav1.at[k,"nav"]/nav1.at[i,"nav"]-nav0.at[k,"nav"]/nav0.at[i,"nav"]) if k<B else np.nan,
                           status="COMPLETE" if k<B else "RIGHT_CENSORED"))
    csv("fund_stock_opportunities",rows)
if __name__=="__main__":main()

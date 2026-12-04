"""Close the one historical extension cohort and persist the two future tracks without backdating receipts."""
from extended_market import *
from collections import defaultdict
from datetime import datetime,timezone
from accounting51 import path_drawdown

def prepare_forward(idx,end,cohort):
    start=idx[end+1]
    assert start>pd.Timestamp(CFG["registered_on"])
    fdir=RUN/"forward";fdir.mkdir(exist_ok=True)
    records=basket_data("record").drop_duplicates()
    endstr=idx[end].strftime("%Y%m%d");records=records[(records.div_proc=="实施")&
        records.imp_ann_date.le(endstr)&records.record_date.le(endstr)&records.ex_date.gt(endstr)].copy()
    records["instrument"]=ident(records.ts_code)
    symbols=pd.read_parquet(PRIV/"close.parquet").columns
    records=records[records.instrument.isin(symbols)].sort_values(["record_date","ts_code","imp_ann_date"])
    records=records.drop_duplicates(["ts_code","record_date","ex_date","pay_date","div_listdate","cash_div_tax","stk_div"])
    claims=[];streams=[]
    for n in CFG["forward"]["accounts"]:
        for ph in CFG["forward"]["phases"]:
            base=EXT/"books"/f"p{ph}"/n;receipt=base/"receipt.json"
            state=json.loads((base/"state_at_close.json").read_text())
            inv=pd.read_parquet(base/"custody.parquet");s=pd.read_parquet(base/"sleeves.parquet")
            st=s[s.i==end].sort_values("p")
            ids=st.p.tolist();assert ids==list(range(10))
            due=[]
            for v in records.itertuples():
                i=idx.get_loc(pd.Timestamp(v.record_date)); j=symbols.get_loc(v.instrument)
                holdings=inv[(inv.i==i)&(inv.j==j)&(inv.shares>0)]
                for row in holdings.itertuples():
                    item=dict(instrument=v.instrument,sleeve=int(row.p),shares_at_record=int(row.shares),record=v.record_date,
                              ex=v.ex_date,pay=v.pay_date,cash_per_share=v.cash_div_tax,share_ratio=v.stk_div,list_date=v.div_listdate,
                              announced=v.imp_ann_date)
                    due.append(item);claims.append(dict(arm=n,phase=ph)|item)
            locks=pd.read_parquet(base/"parking_locks.parquet")
            owned=locks[(locks.i==end)&locks.sleeve.notna()].copy()
            owned["p"]=np.where(owned.leg=="h5",5,0)+owned.sleeve
            own=owned.groupby("p").cents.sum().to_dict()
            equity=[cents(row.cash+row.earmark+row.receivable+row.stock_value)+int(own.get(row.p,0)) for row in st.itertuples()]
            file=fdir/f"{n}_p{ph}_continuous.json"
            jsonout(file,dict(as_of_close=str(idx[end].date()),arm=n,phase=ph,inception=str(idx[A].date()),next_ordinary_session=str(start.date()),
                              next_session_index=end+1,history_A=digest(RUN/"seals/history_A.json"),extended_receipt=digest(receipt),
                              source_state=digest(base/"state_at_close.json"),state=state,prior_sleeve_equity_cents=equity,
                              future_dividend_records=due,eligibility="await a contemporaneous preopen inventory for the first eligible session"))
            for track in CFG["forward"]["tracks"]:
                streams.append(dict(arm=n,phase=ph,track=track,status="FORWARD_PENDING",eligible_from=start.date(),
                        registration=CFG["registered_on"],preopen_receipts=0,after_close_receipts=0,
                        continuous_snapshot=digest(file) if track=="continuous" else None,
                        starting_nav=state["nav"] if track=="continuous" else CAP,cold_build_sessions=10 if track=="cold" else 0,
                        last_historical_mark=idx[end].date() if track=="continuous" else None,
                        reason="first post-registration exchange session is in the future"))
    pd.DataFrame(streams).to_csv(fdir/"streams.csv",index=False)
    pd.DataFrame(claims,columns="arm phase instrument sleeve shares_at_record record ex pay cash_per_share share_ratio list_date announced".split()).to_csv(fdir/"dated_entitlements.csv",index=False)
    return len(streams)
def main():
    h=json.loads((RUN/"seals/history_A.json").read_text());names=h["selected"];idx=days()
    end=idx.get_loc(pd.Timestamp(END));prefix=idx.get_loc(pd.Timestamp(CFG["extension"]["prefix_through"]))
    ix=pd.read_csv(EXT/"official_benchmark_closes.csv",index_col=0,parse_dates=True).iloc[:,0]
    result=[];dups=[];prefixes=[];audit=[];shareaudit=[];overlap=[]
    entered=[]
    for n in names:
        for ph in (0,1):
            key=dict(arm=n,phase=ph);base=EXT/"books"/f"p{ph}"/n
            rec=json.loads((base/"receipt.json").read_text())
            assert all(digest(base/f)==v for f,v in rec["files"].items())
            audit.append(key|rec["audit"]);prefixes.append(pd.read_csv(EXT/"prefix"/f"p{ph}"/n/"checks.csv"))
            d=pd.read_parquet(base/"daily.parquet").set_index("i",verify_integrity=True)
            assert d.index.tolist()==list(range(A,end+1))
            state=json.loads((base/"state_at_close.json").read_text()); assert state["nav"]==d.nav.iat[-1]
            z=d.loc[B+1:end];base_close=d.nav.at[B];new=z.nav.iloc[-1]/base_close-1
            nav=d.loc[B:end,"nav"].copy();nav.index=idx[nav.index]
            dd=path_drawdown(nav);index_return=ix.loc[idx[end]]/ix.loc[idx[B]]-1
            result.append(key|dict(ordinary_days=len(z),start=idx[B+1],base_close=idx[B],end=idx[end],old_terminal_open_extended=rec["transition_open"],
                                    transition_close=base_close,transition_net=base_close/rec["transition_open"]-1,transition_fee=d.at[B,"fee"],
                                    transition_fill=d.at[B,"matched"]/d.at[B,"plan"] if d.at[B,"plan"] else np.nan,
                                    extension_net=new,index_net=index_return,excess=new-index_return,mdd=dd.depth,
                                    peak=dd.peak,trough=dd.trough,recovery=dd.recovery,ending_nav=z.nav.iloc[-1],fees=z.fee.sum(),
                                    fill=z.matched.sum()/z.plan.sum(),mean_stock=(z.stock_value/z.nav).mean()))
            prev=pd.read_csv(base/"overlap_daily.csv");overlap.append(prev.assign(**key))
            rawdiff=pd.read_parquet(base/"overlap_ledger_differences.parquet")
            for (tab,side),grp in rawdiff.groupby(["table","side"]):
                dups.append(key|dict(table=tab,side=side,rows=len(grp),days=grp.i.nunique(),first=idx[grp.i.min()],last=idx[grp.i.max()]))
            ac=pd.read_parquet(base/"actions.parquet")
            j0,j1,j2=pd.read_parquet(PRIV/"daily_members.parquet").columns.get_indexer(["SH601059","SH601198","SH601995"])
            ixday=idx.get_loc(pd.Timestamp("2026-10-29"));act=ac[ac.i==ixday]
            original=[];calculated=[]
            for j,num,code in [(j0,5210,"SH601059"),(j1,4376,"SH601198")]:
                qty=int(-act[(act.kind=="conversion_out")&(act.j==j)].value.sum())
                shares=qty*num//10000;original.append(qty);calculated.append(shares)
                shareaudit.append(key|dict(old=code,original_shares=qty,ratio=num/10000,expected_credit=shares,underlying_remainder=(qty*num%10000)/10000))
            arrived=int(act[(act.kind=="conversion_in")&(act.j==j2)].value.sum());assert arrived==sum(calculated)
            entered.append(key|dict(date=idx[ixday],received_cicc_shares=arrived,combined_expected=sum(calculated),old_shares=sum(original)))
    df=pd.DataFrame(result);df.to_csv(EXT/"account_metrics.csv",index=False)
    pd.concat(overlap,ignore_index=True).to_csv(EXT/"all_overlap_valuations.csv",index=False)
    pd.concat(prefixes,ignore_index=True).to_csv(EXT/"prefix_checks.csv",index=False)
    for label,tab in [("overlap_difference_counts",dups),("independent_reconciliation",audit),("merger_by_issuer",shareaudit),("merger_shares",entered)]:
        pd.DataFrame(tab).to_csv(EXT/(label+".csv"),index=False)
    vals=df.set_index(["arm","phase"]);pairs=[]
    for n in list(CFG["primary"])+[n for n in CFG["conditional"] if n in names]:
        c=(CFG["primary"]|CFG["conditional"])[n]
        controls=[c["control"]]+([c["additional_control"]] if "additional_control" in c else [])
        for ref in controls:
            for ph in (0,1):
                a,b=vals.loc[n,ph],vals.loc[ref,ph]
                pairs.append(dict(arm=n,control=ref,phase=ph,net_gap_pp=100*(a.extension_net-b.extension_net),
                                  mdd_gap_pp=100*(a.mdd-b.mdd),fill_gap_pp=100*(a.fill-b.fill)))
    pd.DataFrame(pairs).to_csv(EXT/"direct_pairs.csv",index=False)
    num=prepare_forward(idx,end,names)
    print("extension accounts",len(df),"ordinary days",len(z),"prefix checks",sum(map(len,prefixes)),"forward streams",num)
if __name__=="__main__":main()

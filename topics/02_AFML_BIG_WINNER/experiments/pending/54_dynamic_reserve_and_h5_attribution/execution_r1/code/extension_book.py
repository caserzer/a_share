"""Ordinary-close historical continuation using the same frozen book classes and dated ETF markets."""
import copy
import pickle
from dataclasses import asdict
from collections import defaultdict
from types import SimpleNamespace
from extended_market import *
from books54 import PrimaryBook
from contract54 import equity_target
from controls52 import vol_budget
from run_parking import ParkingBook
import funds52
import treasury
import variants
from postsale import PostSale
from settle import frame

def inputs():
    idx=days();end=idx.get_loc(pd.Timestamp(END));prefix=idx.get_loc(pd.Timestamp(CFG["extension"]["prefix_through"]))
    native=rt.engine.context();orig=native[1]
    with gzip.open(EXT/"native_extension_market.pkl.gz","rb") as fp:market=pickle.load(fp)
    h=table(raw(MD/"benchmark_all.json.gz")).set_index("trade_date").close;h.index=pd.to_datetime(h.index)
    history=benchmark();series=pd.concat([history,h[h.index>history.index[-1]]]).sort_index()
    assert series.reindex(idx[A-25:end]).notna().all()
    ret=series.pct_change(fill_method=None);vol=ret.rolling(20).std(ddof=1)*np.sqrt(252)
    sym=pd.Series([vol_budget(vol.at[idx[i-1]],.13) for i in range(A,end+1)],index=range(A,end+1))
    semi=pd.read_csv(OUT/"D3_targets.csv",float_precision="round_trip").set_index("i").semi20
    semi=pd.concat([semi.loc[A:B-1],pd.Series({i:equity_target(ret.loc[:idx[i-1]].tail(30).tolist(),"semi20") for i in range(B,end+1)})])
    ranks=pd.read_parquet(EXT/"frozen_ranks.parquet");groups=dict(orig)
    for i,g in ranks.groupby("entry_idx"):
        assert i not in groups
        g=g.copy();g.index=market.symbols.get_indexer(g.instrument);assert g.index.min()>=0
        groups[i]=SimpleNamespace(ridge=g.sort_values("r").index.tolist(),alpha=g.sort_values("q").index.tolist(),r=g.r.to_dict(),q=g.q.to_dict(),
                                  liq=g.ami_ok.to_dict(),adv=g.adv_ok.to_dict())
    assert all(i in groups for i in range(idx.get_loc(pd.Timestamp(FIRST)),end+1))
    get=funds52.raw;codes=CFG["rules"]["fund"]["codes"]
    def verified_raw(code,api):
        old=get(code,api);new=table(raw(DEST/(api+"_"+code+".json.gz")))
        if api=="fund_div":return pd.concat([old,new],ignore_index=True).drop_duplicates()
        common=old.merge(new,on=["trade_date","ts_code"],suffixes=("_old","_new"))
        for field in (["open","close","vol"] if api=="fund_daily" else ["adj_factor"]):
            np.testing.assert_allclose(common[field+"_old"],common[field+"_new"],atol=1e-8,rtol=0)
        return pd.concat([old,new.loc[~new.trade_date.isin(old.trade_date)]],ignore_index=True)
    with rt.engine.override(funds52,"raw",verified_raw):
        markets={k:funds52.FundMarket(idx[A-1:end+1],(k,)) for k in codes}
    ctx=(market,groups,*native[2:])
    rt.CONFIG["arms"].update(yaml.safe_load((rt.ROOT/"parking.yaml").read_text())["arms"])
    rt.engine.parent.DAYS=idx;rt.engine.fc.CONTINUOUS_SPAN=(str(idx[A].date()),str(idx[-1].date()))
    treasury.DAYS=idx
    treasury.FundMarket=lambda unused,codes:markets[codes[0]]
    return idx,end,prefix,ctx,vol,{"sym20":sym,"semi20":semi},markets

def make(arm,ph,ctx,vol,targets,markets,idx,end):
    variants.B=B
    if arm=="P00":
        b=ParkingBook(ctx,SimpleNamespace(events={},quotes={}),arm,ph,vol);st=b
    elif arm in set(CFG["primary"])|{"P_LEG","P_SLEEVE"}|TEN_CASH:
        st=stock_for_arm(ctx,CFG,arm,ph);b=PrimaryBook(st,CFG,arm,ph,targets["sym20"].at.__getitem__)
    else:
        b=(PostSale if arm=="POSTSALE" else variants.Variant)(ctx,CFG,arm,ph);st=b.stock
        b.targets=targets[b.spec["signal"]]
    st.b=len(idx)-1
    variants.B=st.b
    return b,st

def opening(b,st,i,date):
    c=copy.copy(st)
    for n in ["pos","cash","claims","pending","due"]:setattr(c,n,getattr(st,n).copy())
    c.log=defaultdict(list);c.listing=copy.deepcopy(st.listing);c.pay=copy.deepcopy(st.pay)
    c.i=i;c.date=str(date.date());c.mark=c.m.op[i];c.overnight()
    total=float(np.sum(c.cash+c.claims+st.idle()))+float(((c.pos+c.pending)*np.nan_to_num(c.mark)).sum())
    if b is st: return total+b.money/100
    owed=sum(q.cents for q in b.state.unpaid)/100
    fund=getattr(b,"fund",None)
    if fund is None:return total+owed+b.state.unassigned/100
    assert not fund.market.events.get(str(date.date()),[]) # no ETF ex-date in the registered transition
    mark=fund.market.quotes[fund.code,str(date.date())][0]
    return total+owed+(fund.money+sum(fund.div.outstanding()))/100+fund.units[fund.code]*mark

def frames(arm,b,st):
    schema=rt.engine.SCHEMA|rt.engine.EXTRA
    f={k:frame(st.log[k],schema[k]) for k in rt.TABLES}
    if arm=="P00":
        b.supplement(f)
        f["control"]=frame(b.controls,"i signal_date target_eq")
        return f
    f["stock_daily"]=f["daily"]
    f["daily"]=frame(b.log["daily"],schema["daily"])
    if getattr(b,"fund",None):
        f["daily"]["etf_value"]=[v["fund_value"] for v in b.fund.daily]
        f.update(b.fund.frames())
    for k,cols in {"requests":"i request_id equity_fraction request","deposits":"i request_id leg sleeve cents","balances":"i ridge h5 locked","locks":"i leg sleeve cents"}.items():
        f["parking_"+k]=frame(b.log["parking_"+k],cols)
    keys="request_id assigned_session leg sleeve cents"
    f["parking_assignments"]=frame([asdict(x) for x in b.log["parking_assignments"]],keys)
    pay=f["parking_payments"]=frame([asdict(x.claim)|dict(paid_session=x.paid_session,paid_sleeve=x.paid_sleeve,wait=x.waiting_sessions) for x in b.log["parking_payments"]],keys+" paid_session paid_sleeve wait")
    f["corridor_transfers"]=f["transfers"].copy()
    f["corridor_tranches"]=frame(st.log["corridor_tranches"],"i p direction cents tranche")
    f["internal_balances"]=frame(b.log["internal_balances"],"i p cents")
    f["internal_transfers"]=frame(b.log["internal_transfers"],schema["transfers"])
    moves=[(x.i,x.sleeve+(st.rs if x.leg=="h5" else 0),"withheld",x.cents) for x in f["parking_deposits"].itertuples()]
    moves += [(x.paid_session,x.paid_sleeve+(st.rs if x.leg=="h5" else 0),"released",x.cents) for x in pay.itertuples()]
    f["transfers"]=pd.concat([f["transfers"],frame(moves,schema["transfers"]),f["internal_transfers"]],ignore_index=True).sort_values(["i","p"],kind="stable").reset_index(drop=True)
    return f

def continuous_audit(f,st,end):
    from audit50 import err
    s=f["sleeves"].set_index(["i","p"]);t=f["custody"];d=f["stock_daily"].set_index("i")
    a=f["actions"];flows=f["flows"];tr=f["transfers"];key=["i","p","j"];sp=key[:2]
    def act(kind,keys):return a[a.kind.eq(kind)].groupby(keys).value.sum().astype(float)
    prev=t[t.i<end].assign(i=lambda x:x.i+1).set_index(key);cust=t.set_index(key)
    shares=prev.shares.add(flows.groupby(key).shares.sum(),fill_value=0)
    for k in ("listed","conversion_in","conversion_out"):shares=shares.add(act(k,key),fill_value=0)
    pending=prev.pending.add(act("share_entitlement",key),fill_value=0).sub(act("listed",key),fill_value=0)
    signed=tr.assign(v=np.where(tr.event=="released",1,-1)*tr.cents/100).groupby(sp).v.sum().astype(float)
    paid=act("payment",sp).reindex(s.index,fill_value=0)
    spent=flows.assign(v=flows.shares*flows.price+flows.fee).groupby(sp).v.sum()
    money=paid.add(signed,fill_value=0).sub(spent,fill_value=0).reindex(s.index,fill_value=0).groupby(level="p").cumsum()+st.initial[s.index.get_level_values("p")]
    claims=(act("entitlement",sp).reindex(s.index,fill_value=0)-paid).groupby(level="p").cumsum()
    value=t.assign(v=(t.shares+t.pending)*st.m.cl[t.i,t.j]).groupby(sp).v.sum()
    fees=flows.groupby(["i","clock","j"]).fee.sum();orders=f["orders"].set_index(["i","clock","j"])
    nav=f["daily"]
    errors=dict(shares=max(err(shares,cust.shares),err(pending,cust.pending),err(flows.groupby(["i","clock","j"]).shares.sum(),orders.external)),
                cash=max(err(money,s.cash),err((s.cash+s.earmark).groupby("i").sum()+st.reserve,d.cash)),claims=err(claims,s.receivable),
                value=err(value,s.stock_value),fees=err(fees,orders.fee),nav=float((nav.nav-nav.cash-nav.receivable-nav.stock_value-nav.get("etf_value",0)).abs().max()))
    assert len(d)==end-A+1 and len(s)==len(d)*len(st.cash) and errors["shares"]==0 and max(errors.values())<.005,errors
    return errors

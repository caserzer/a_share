"""Extend the native daily market using dated prices, price limits, suspension and entitlement records."""
from extension_collect import *
from collections import defaultdict

EXT=RUN/"extension";EXT.mkdir(exist_ok=True)
PRIV=next(ROOT.parent.glob("36_*/private"))
MD=DEST/"market"
def basket_data(prefix):
    return pd.concat([table(raw(p)) for p in sorted(MD.glob(prefix+"-*.json.gz"))],ignore_index=True)
def days():
    new=table(raw(MD/"calendar_to_year_end.json.gz"))
    return DAYS.union(pd.DatetimeIndex(pd.to_datetime(new.loc[new.is_open==1,"cal_date"]))).sort_values()
def ident(t):return t.str[-2:]+t.str[:6]

def build():
    assert (RUN/"seals/history_A.json").is_file()
    m=rt.engine.native.load_market();idx=days();symbols=m.symbols;start=pd.Timestamp(FIRST);end=pd.Timestamp(END)
    until=idx.get_loc(end);days_recent=idx[(idx>=start)&(idx<=end)]
    t=basket_data("daily"); t["instrument"]=ident(t.ts_code);t["date"]=pd.to_datetime(t.trade_date)
    t=t[t.instrument.isin(symbols)]
    lim=basket_data("stk_limit");lim["instrument"]=ident(lim.ts_code);lim["date"]=pd.to_datetime(lim.trade_date)
    susp=basket_data("suspend_d");susp["instrument"]=ident(susp.ts_code);susp["date"]=pd.to_datetime(susp.trade_date)
    adj=basket_data("adj_factor");adj["instrument"]=ident(adj.ts_code);adj["date"]=pd.to_datetime(adj.trade_date)
    def panel(data,col):return data.pivot(index="date",columns="instrument",values=col).reindex(index=days_recent,columns=symbols)
    close,op,vol,amount,pre=[panel(t,k) for k in ["close","open","vol","amount","pre_close"]]
    up,down=[panel(lim,k) for k in ["up_limit","down_limit"]]
    factor=panel(adj,"adj_factor")
    def suspended(all_events):
        f=susp[susp.suspend_type=="S"]
        if not all_events:f=f[f.suspend_timing.isna()|f.suspend_timing.eq("")]
        return f.assign(v=1).pivot_table(index="date",columns="instrument",values="v",aggfunc="max").reindex_like(close).eq(1)
    sus=suspended(False);anysus=suspended(True)
    old_end=DAYS[-1];overlap=days_recent[days_recent<=old_end]; fresh=days_recent[days_recent>old_end]
    native_close=pd.read_parquet(PRIV/"close.parquet");native_open=pd.read_parquet(PRIV/"open.parquet")
    frozen_sym=sorted(set(pd.read_csv(DEST/"source_compatible/forward/input_checks"/SIGNAL/"membership"/(SIGNAL+".csv")).code.str.replace(".","",regex=False).str.upper()))
    evidence=[]
    for label,old,new in [("raw_open",native_open,op),("raw_close",native_close,close),("up",pd.DataFrame(m.up,index=DAYS,columns=symbols),up),("down",pd.DataFrame(m.down,index=DAYS,columns=symbols),down)]:
        a=old.loc[overlap,frozen_sym];b=new.loc[overlap,frozen_sym]
        diff=(a-b).abs();evidence.append(dict(item=label,overlap_cells=a.size,priced_in_both=diff.notna().sum().sum(),diff_over_half_cent=(diff>.005).sum().sum(),
                                              missing_one_side=(a.isna()!=b.isna()).sum().sum(),max_abs=diff.max().max()))
    pd.DataFrame(evidence).to_csv(EXT/"market_overlap.csv",index=False)
    div=basket_data("dividend")
    ex_records=basket_data("record")
    div=pd.concat([div,ex_records],ignore_index=True).drop_duplicates()
    div["instrument"]=ident(div.ts_code);div=div[(div.div_proc=="实施")&div.instrument.isin(symbols)&div.ex_date.notna()].copy()
    for k in ("record_date","ex_date","pay_date","div_listdate","imp_ann_date"):div[k]=pd.to_datetime(div[k])
    div["cash_div_tax"]=div.cash_div_tax.fillna(0.);div["stk_div"]=div.stk_div.fillna(div[["stk_bo_rate","stk_co_rate"]].sum(axis=1,min_count=1)).fillna(0.)
    corp=pd.concat([pd.DataFrame(raw(p)["result"]["data"]) for p in sorted(MD.glob("corporate-*.json.gz"))],ignore_index=True)
    corp["instrument"]=ident(corp.SECUCODE);corp["date"]=pd.to_datetime(corp.EX_DIVIDEND_DATE)
    terms=["record_date","pay_date","div_listdate","cash_div_tax","stk_div"];known=[];bad=set()
    for (dt,sym),g in div.groupby(["ex_date","instrument"]):
        if dt<start or dt>end:continue
        q=g[g.imp_ann_date<dt].sort_values("imp_ann_date").drop_duplicates(terms)
        if len(q)>1:
            retail=corp[(corp.instrument==sym)&(corp.date==dt)].IMPL_PLAN_PROFILE.str.extract(r"中小股东10派([0-9.]+)元")[0].dropna().astype(float).unique()/10
            if len(retail)==1:
                v=q[np.isclose(q.cash_div_tax,retail[0],atol=1e-8,rtol=0)]
                if len(v)==1:q=v
        if len(q)>1:
            prior=close[sym].loc[:dt].iloc[:-1].dropna()
            prev=prior.iloc[-1] if len(prior) else native_close[sym].loc[:dt].iloc[:-1].dropna().iloc[-1]
            candidates=[q]+[q.iloc[[k]] for k in range(len(q))]
            order=sorted((abs((prev-z.cash_div_tax.sum())/(1+z.stk_div.sum())-pre.at[dt,sym]),k) for k,z in enumerate(candidates))
            if np.isfinite(order[0][0]) and order[0][0]<=.011 and order[1][0]-order[0][0]>1e-7:q=candidates[order[0][1]]
            else:bad.add((dt,sym));continue
        if q.empty or not (q.record_date<dt).all() or (q.cash_div_tax.gt(0)&~q.pay_date.ge(dt)).any() or (q.stk_div.gt(0)&~q.div_listdate.ge(dt)).any():
            bad.add((dt,sym));continue
        known.extend(q.to_dict("records"))
    known=pd.DataFrame(known)
    ca_keys=set(zip(known.ex_date,known.instrument))
    for dt,sym in zip(corp.date,corp.instrument):
        if sym in symbols and (dt,sym) not in ca_keys:bad.add((dt,sym))
    rights=pd.DataFrame(raw(DEST/"rights_latest.json.gz")["result"]["data"])
    rights["date"]=pd.to_datetime(rights.EX_DIVIDEND_DATE); rights["instrument"]=ident(rights.SECUCODE)
    rights=rights[rights.date.between(start,end)&rights.instrument.isin(symbols)]
    rights_keys=set(zip(rights.date,rights.instrument))
    def add(x):
        name,j=x;return idx.get_loc(name),symbols.get_loc(j)
    # Keep rows already sealed in the native market. Replace the tail with new observations.
    for row in known.itertuples():
        dt,sym=row.ex_date,row.instrument
        if dt<=old_end:continue
        i,j=add((dt,sym)); rec=idx.get_loc(row.record_date); pay=idx.searchsorted(row.pay_date) if row.cash_div_tax else i
        li=idx.searchsorted(row.div_listdate) if row.stk_div else i
        m.actions[i].append((j,rec,row.cash_div_tax,pay,row.stk_div,li));m.records[rec].add(j);m.covered.add((i,j))
    for dt,sym in bad:
        if dt>old_end:m.unresolved.add(add((dt,sym)))
    for x in rights_keys:m.rights.add(add(x))
    jump=(factor.ffill().pct_change(fill_method=None).abs()>1e-8)
    fullclose=pd.concat([native_close.loc[:old_end],close.loc[fresh]])
    carry=fullclose.ffill(limit=20).loc[fresh].where(sus.loc[fresh]); cl=close.loc[fresh].fillna(carry); opmark=op.loc[fresh].fillna(carry)
    for row in known.itertuples():
        dt,sym=row.ex_date,row.instrument
        if dt not in fresh or not sus.at[dt,sym] or pd.notna(close.at[dt,sym]):continue
        old=fullclose.loc[fullclose.index<dt,sym].dropna()
        if not len(old):continue
        for d in fresh[fresh>=dt]:
            if not sus.at[d,sym] or pd.notna(close.at[d,sym]):break
            cl.at[d,sym]=opmark.at[d,sym]=(old.iloc[-1]-row.cash_div_tax)/(1+row.stk_div)
    real=op.gt(0)&vol.gt(0)&up.gt(down)&~sus
    buy=(real&op.lt(up-1e-6));sell=(real&op.gt(down+1e-6));active=(buy|sell)&close.gt(0)
    for attr,new in [("op",opmark),("cl",cl),("up",up),("down",down),("factor_jump",jump),("buy",buy),("sell",sell),("active_close",active)]:
        if attr=="active_close": base=(m.buy[:len(DAYS)]|m.sell[:len(DAYS)])&native_close.gt(0).to_numpy()
        else:base=getattr(m,attr)
        setattr(m,attr,np.concatenate([base,new.loc[fresh].to_numpy()]))
    # Rebuild frozen F0 tradability and 20-close raw Amihud and ADV, with historical warm-up.
    since=pd.Timestamp("2026-07-01")
    look=idx[(idx>=since)&(idx<=end)]
    def old(k):return pd.read_parquet(PRIV/(k+".parquet")).loc[since:old_end].reindex(columns=symbols)
    def link(o,n):return pd.concat([o,n.loc[fresh]])
    rawclose=link(old("close"),close);money=link(old("money"),amount*1000);volume=link(old("volume"),vol*100)
    vendor=old("vendor_trade_status");opening=old("opening_trade_status_v2")
    se=pd.read_parquet(PRIV/"suspensions/daily.parquet");se=se[se.suspend_type=="S"].copy()
    se["instrument"]=ident(se.ts_code);se["date"]=pd.to_datetime(se.trade_date)
    os=se.assign(v=1).pivot_table(index="date",columns="instrument",values="v",aggfunc="max").reindex_like(vendor).eq(1)
    valid=link((~(os|vendor.eq(0)))&old("close").gt(0)&(old("money").gt(0)|old("volume").gt(0)|(old("money").eq(0)&old("volume").eq(0)&opening.eq(1))),
               ~anysus&close.gt(0)&(amount.gt(0)|vol.gt(0)))
    m_amount=(money/1e6).where(valid&money.ge(0))
    of=old("qfq_close")/old("close")
    ordinary=link(of.pct_change(fill_method=None).abs().lt(1e-9),factor.pct_change(fill_method=None).abs().lt(1e-9))
    ret=rawclose.pct_change(fill_method=None).where(ordinary)
    for i in range(idx.searchsorted(since)+1,until+1):
        dt=idx[i]
        for j,rec,dividend,pay,ratio,listing in m.actions.get(i,[]):
            sym=symbols[j]
            ret.at[dt,sym]=(rawclose.at[dt,sym]*(1+ratio)+dividend)/rawclose.at[idx[i-1],sym]-1
    for i,j in m.unresolved|m.rights:
        if since<=idx[i]<=end:ret.at[idx[i],symbols[j]]=np.nan
    impact=ret.where(valid&valid.shift(1,fill_value=False)).abs()/m_amount.where(m_amount>0)
    ami=impact.rolling(20,min_periods=15).mean();adv=m_amount.rolling(20,min_periods=15).mean()
    item=pd.concat([ami.stack().rename("amihud20_raw"),adv.stack().rename("adv20_raw")],axis=1).rename_axis(["signal_date","instrument"]).reset_index()
    item.to_parquet(EXT/"liquidity.parquet",index=False,compression="zstd")
    old_f=pd.read_parquet(next(ROOT.parent.glob("47_*/execution_r2/results/f0_300_daily.parquet")),
         columns=["signal_date","instrument","amihud20_raw","adv20_raw"],filters=[("signal_date",">=",pd.Timestamp("2026-09-01"))])
    test=old_f.merge(item,on=["signal_date","instrument"],how="left",suffixes=("_old","_new"))
    parity=[]
    for col in ("amihud20_raw","adv20_raw"):
        a,b=test[col+"_old"],test[col+"_new"]; parity.append(dict(field=col,keys=len(a),missing_disagreements=int((a.isna()!=b.isna()).sum()),max_error=(a-b).abs().max()))
        np.testing.assert_allclose(a,b,atol=1e-10,rtol=1e-9,equal_nan=True)
    pd.DataFrame(parity).to_csv(EXT/"liquidity_overlap.csv",index=False)
    import pickle
    with gzip.GzipFile(EXT/"native_extension_market.pkl.gz","wb",compresslevel=3,mtime=0) as fd:pickle.dump(m,fd,protocol=5)
    pd.DataFrame(known).to_parquet(EXT/"implemented_actions.parquet",index=False)
    pd.DataFrame(sorted(bad),columns=["date","instrument"]).to_csv(EXT/"unresolved_actions.csv",index=False)
    missing=(~sus&~(close.gt(0)&op.gt(0)&vol.ge(0)&up.gt(down))).loc[:,frozen_sym]
    pd.DataFrame(np.argwhere(missing.to_numpy()),columns=["row","col"]).assign(
        date=lambda z:missing.index[z.row],instrument=lambda z:missing.columns[z.col]).to_csv(EXT/"missing_active_quotes.csv",index=False)
    print("market",len(fresh),"new sessions",len(known),"entitlement rows",len(bad),"unresolved",missing.sum().sum(),"missing current-list quotes",flush=True)
if __name__=="__main__":build()

"""Cross-check sealed Alpha101 values with direct bar and interval calculations."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata

from prepare_signals import OUT, PRIVATE, PENDING

DATES = pd.to_datetime(["2017-04-06","2019-04-18","2021-12-23","2022-04-18","2025-04-18","2026-09-17"])


def audit():
    dest = OUT/"sources/alpha101_audit"
    dest.mkdir(parents=True,exist_ok=True)
    read = lambda name: pd.read_parquet(PRIVATE/(name+".parquet")).loc[:"2026-10-09"]
    c,h,l,v,m,mem = map(read,["close","high","low","volume","money","daily_members"])
    ret = read("qfq_close").pct_change(fill_method=None)
    v = v.where(v>0)
    m = m.where(m>0)
    vwap = m/v
    adv = m.rolling(20).mean()
    ok = mem & vwap.notna() & h.notna() & l.notna()
    out = {"vwap_observations":int(ok.to_numpy().sum()),
           "vwap_outside_low_high_plus_0_011":int((((vwap>h+.011)|(vwap<l-.011))&ok).to_numpy().sum()),
           "vwap_to_close_quantiles":np.nanquantile((vwap/c).where(ok).to_numpy(),[.001,.5,.999]).tolist()}
    table = pd.read_parquet(OUT/"features/alpha101/300.parquet",columns=["signal_date","instrument","alpha007","alpha021","alpha024","alpha056","alpha058"])
    a7 = -c.diff(7).abs().rolling(60).rank(pct=True)*np.sign(c.diff(7))
    a7 = a7.where(v>adv,-1).where(v.notna() & adv.notna())
    xi = c.index.get_indexer(table.signal_date)
    xj = c.columns.get_indexer(table.instrument)
    mask_cny, mask_shares = v>adv,v>v.rolling(20).mean()
    have = (adv.notna() & v.rolling(20).mean().notna() & v.notna()).to_numpy()[xi,xj]
    ga,gb = (a.to_numpy()[xi,xj][have] for a in (mask_cny,mask_shares))
    out["alpha007_volume_gate"] = dict(both_observed=int(have.sum()),original_amount_true=int(ga.sum()),
                                       author_share_volume_true=int(gb.sum()),gate_disagreement=int((ga!=gb).sum()))
    ref = {"alpha007": a7}
    fast = c.rolling(2).mean()
    slow = c.rolling(8).mean()
    sd = c.rolling(8).std()
    gate = pd.DataFrame(np.where(v>=adv,1.,-1.),index=c.index,columns=c.columns).where(v.notna()&adv.notna())
    gate = gate.where(~(fast<slow-sd),1).where(~(fast>slow+sd),-1).where(fast.notna()&slow.notna())
    ref["alpha021"] = gate
    change = c.rolling(100).mean().diff(100)/c.shift(100)
    ref["alpha024"] = (-c.diff(3)).where(change>.05, c.rolling(100).min()-c).where(change.notna())
    capdir = next(PENDING.glob("43_*/outputs/sources"))
    cap = {}
    for symbol in c.columns:
        path = capdir/f"cap_{symbol}.parquet"
        if path.exists():
            frame = pd.read_parquet(path,columns=["trade_date","total_mv"])
            cap[symbol] = frame.set_index(pd.to_datetime(frame.trade_date)).total_mv*10000
    cap = pd.DataFrame(cap).reindex(index=c.index,columns=c.columns)
    def rank(x):
        return x.replace([np.inf,-np.inf],np.nan).where(mem).rank(axis=1,pct=True)
    ref["alpha056"] = -rank(ret.rolling(10).sum()/ret.rolling(2).sum().rolling(3).sum())*rank(ret*cap)
    out["cap_valid_member_rows"] = int(cap.where(mem).count().sum())
    out["fixed_weight_release_daily_signal_counts_2025"] = {
        "total":int((mem.index.year==2025).sum()),
        "close_before_publication":int(((mem.index.year==2025)&(mem.index<="2025-12-18")).sum())}
    # Independent per-day interval lookup, preserving overlap conflicts and the transition gap.
    root = Path.home()/".cache/a_share/ep32"
    old = pd.read_parquet(root/"extension_v2/sources/legacy_members.parquet")
    old = old.loc[old.level.eq("L2")].copy()
    catalog = pd.read_parquet(root/"extension_v2/sources/legacy_catalog.parquet").set_index("index_code")
    old = old.assign(group=old.index_code.map(catalog.parent_code)).rename(columns={"con_code":"ts_code"})
    new = pd.read_parquet(root/"industry_v1/members.parquet").rename(columns={"l1_code":"group"})
    a58 = pd.DataFrame(index=DATES,columns=c.columns,dtype=float)
    records = []
    for t in DATES:
        i = c.index.get_loc(t)
        dates = c.index[max(0,i-12):i+1]
        means = []
        for dt in dates:
            src = old if dt<pd.Timestamp("2021-12-01") else new
            d = dt.strftime("%Y%m%d")
            line = src.loc[src.in_date.lt(d) & (src.out_date.isna() | src.out_date.gt(d)) & src.group.notna(),["ts_code","group"]].drop_duplicates().copy()
            line["symbol"] = line.ts_code.str[-2:]+line.ts_code.str[:6]
            dedup = line.loc[~line.symbol.duplicated(keep=False)].set_index("symbol").group
            a = vwap.loc[dt].where(mem.loc[dt]).copy()
            if pd.Timestamp("2021-12-01")<=dt<pd.Timestamp("2022-01-01"):
                a[:] = np.nan
            centered = a-a.groupby(dedup).transform("mean")
            means.append(centered)
        z = pd.DataFrame(means,index=dates,columns=c.columns).to_numpy()
        vv = v.loc[dates].to_numpy()
        for j in np.flatnonzero(mem.loc[t].to_numpy()):
            scores = []
            for end in range(2,len(dates)):
                a,b = z[end-2:end+1,j],vv[end-2:end+1,j]
                scores.append(np.corrcoef(a,b)[0,1] if np.isfinite(a+b).all() and min(np.ptp(a),np.ptp(b))>1e-12 else np.nan)
            decay = np.convolve(scores,np.arange(7,0,-1)/28,mode="valid")[-5:]
            if len(decay)==5 and np.isfinite(decay).all():
                a58.loc[t,c.columns[j]] = -rankdata(decay)[-1]/5
    ref["alpha058"] = a58
    for name,mat in ref.items():
        sample = table.loc[table.signal_date.isin(DATES)] if name=="alpha058" else table
        vals = mat.to_numpy()[mat.index.get_indexer(sample.signal_date),mat.columns.get_indexer(sample.instrument)]
        actual = sample[name].to_numpy()
        d = np.abs(vals-actual)
        mismissing = np.count_nonzero(np.isnan(vals)!=np.isnan(actual))
        close = np.isclose(vals,actual,rtol=1e-6,atol=1e-7,equal_nan=True)
        assert close.all(), (name, np.count_nonzero(~close))
        records.append(dict(factor=name,rows=len(sample),finite=int(np.isfinite(vals).sum()),
                            null_disagreements=int(mismissing),rows_abs_error_gt_1e_5=int(np.sum(d>1e-5)),
                            max_abs_error=float(np.nanmax(d)),within_float32_precision=int(close.sum())))
    out["factor_reconciliation"] = records
    (dest/"independent_checks.json").write_text(json.dumps(out,indent=2)+"\n")
    print(json.dumps(out),flush=True)


if __name__=="__main__":
    audit()

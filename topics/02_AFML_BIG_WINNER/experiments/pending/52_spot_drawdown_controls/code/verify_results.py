"""Rebuild whole-account cash and custody, fund balances and the registered inventory."""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from collections import Counter
import json
import multiprocessing as mp
import subprocess

import numpy as np
import pandas as pd
import yaml

import runtime52 as rt
from funds52 import cents
from signals52 import sector_panel


def verify_funds(f,dates,initial):
    d=f["daily"].set_index("i")
    t=f["treasury"].set_index("i")
    stock=f["stock_daily"].set_index("i")
    orders=f.get("treasury_orders",pd.DataFrame(columns="i code side price requested filled fee_cents volume_shares".split()))
    parts=f["treasury_positions"]
    cash=np.full(len(t),initial,dtype=np.int64)
    movement=t.to_fund_cents.to_numpy().copy()
    mapping=dict(zip(t.index,range(len(t))))
    assert (orders.filled<=orders.requested).all() and (orders.filled<=orders.volume_shares).all()
    assert (orders.filled%100==0).all() and (orders.requested%100==0).all()
    for x in orders.itertuples():
        principal=cents(Decimal(str(x.price))*int(x.filled))
        charge=max(500,(principal*3+5000)//10000) if principal else 0
        assert charge==x.fee_cents
        movement[mapping[x.i]]+=(principal if x.side=="sell" else -principal)-charge
    events=f["treasury_events"]
    settled=events[events.event.eq("pay")].groupby("i").cents.sum().reindex(t.index,fill_value=0).to_numpy(dtype=int)
    earned=events[events.event.eq("ex")].groupby("i").cents.sum().reindex(t.index,fill_value=0).to_numpy(dtype=int)
    np.testing.assert_array_equal(settled,t.paid_cents)
    np.testing.assert_array_equal(earned,t.earned_cents)
    cash+=np.cumsum(movement+settled)
    np.testing.assert_array_equal(cash,np.rint(t.reserve_cash*100))
    np.testing.assert_array_equal(np.cumsum(earned-settled),np.rint(t.fund_claims*100))
    value=pd.Series(0.,index=t.index)
    for code,bal in parts.groupby("code"):
        bal=bal.set_index("i").loc[t.index]
        o=orders[orders.code.eq(code)]
        units=o.assign(delta=np.where(o.side.eq("buy"),o.filled,-o.filled)).groupby("i").delta.sum().reindex(t.index,fill_value=0).cumsum()
        np.testing.assert_array_equal(units,bal.units)
        for ev in events[events.code.eq(code)&events.event.eq("record")].itertuples():
            assert ev.record_units==bal.at[ev.i,"units"]
        value+=units*bal.mark
    np.testing.assert_allclose(t.fund_value,value,atol=1e-7,rtol=0)
    total=stock.nav+t.reserve_cash+t.fund_claims+value
    assert not orders.i.eq(t.index[-1]).any()
    return float((total-d.nav).abs().max())


def verify_one(task):
    name,phase=task
    folder=rt.folder(name,phase)
    receipt=json.loads((folder/"receipt.json").read_text())
    assert receipt["name"]==name and receipt["phase"]==phase
    assert receipt["registration"]==rt.engine.digest(rt.ROOT/"registration.sha256")
    for path,sha in receipt["dependencies"].items():
        child=rt.ROOT/"code"/path
        if not child.exists():
            child=rt.ROOT/path
        assert rt.engine.digest(child)==sha
    assert set(receipt["files"])=={x.name for x in folder.glob("*.parquet")}
    f={}
    for path,sha in receipt["files"].items():
        assert rt.engine.digest(folder/path)==sha
        f[Path(path).stem]=pd.read_parquet(folder/path)
    d=f["daily"]
    assert len(d)==1391 and np.array_equal(pd.to_datetime(d.date).to_numpy(),dates.to_numpy())
    assert np.isfinite(d[["nav","stock_value","cash","fee","receivable"]]).all().all()
    assert (d.cash>=-1e-7).all() and (d.nav>0).all()
    assert not f["orders"].i.eq(d.i.iloc[-1]).any()
    cfg=rt.spec(name)
    rs=10 if cfg.get("stagger") else 5
    reserve=1500000 if name=="C03" else int(rt.CAP*cfg.get("reserve",0))
    h5=0 if name=="C03" else (rt.CAP-reserve)*.30
    initial=np.array([(rt.CAP-reserve-h5)/rs]*rs+[h5/5]*5)
    if rs==10:
        initial[:rs]=[round(3500000*(7+(p+phase)%2)/75,2) for p in range(10)]
        initial[0]+=3500000-initial[:rs].sum()
    fund_error=0.
    if name.startswith(("F","P")):
        fund_error=verify_funds(f,dates,reserve*100)
        f["daily"]=f["stock_daily"]
        reserve=0
    minimal=SimpleNamespace(m=market,initial=initial,reserve=reserve,cash=initial,b=int(d.i.iloc[-1]))
    errors=rt.audit(minimal,f)
    if name in ("C00","C01","C02","C03"):
        for k in receipt["ep51_exact"]:
            pd.testing.assert_frame_equal(f[k],pd.read_parquet(rt.parent_folder(name,phase)/(k+".parquet")),
                                          check_dtype=False,check_exact=True)
    for col in ["nav","cash","receivable","stock_value","fee","plan","matched"]:
        assert np.isfinite(d[col]).all()
    calculated=1-d.nav.div(d.nav.cummax().clip(lower=rt.CAP)).min()
    assert abs(calculated-metrics.at[(phase,name),"full_mdd"])<1e-11
    assert abs(d.nav.iloc[-1]/rt.CAP-1-metrics.at[(phase,name),"net"])<1e-11
    if "concentration" in f:
        con=f["concentration"]
        assert (con.query("permitted_shares > 0").protected_total_cny<=con.query("permitted_shares > 0").limit_cny+1e-6).all()
    unknown=denom=0.
    if name in ("B02","S04","G04","G05","G06","J01","J02"):
        c=f["custody"]
        c=c[c.i<d.i.iloc[-1]]
        value=(c.shares+c.pending)*market.cl[c.i,c.j]
        unknown=value[sectors[c.i-1,c.j]==0].sum()
        denom=value.sum()
    changes=f.get("decisions",pd.DataFrame(columns=["change"]))
    return dict(phase=phase,arm=name,verified_files=len(receipt["files"]),
                exact_parent_tables=len(receipt["ep51_exact"]),**errors,
                etf_nav_error=fund_error,removed_seats=int(changes.change.eq("removed").sum()),
                replaced_seats=int(changes.change.eq("replacement").sum()),
                prior_sector_coverage=1-unknown/denom if denom else np.nan)


if __name__=="__main__":
    subprocess.run(["sha256sum","--quiet","-c","parking-registration.sha256"],cwd=rt.ROOT,check=True)
    rt.CONFIG["arms"].update(yaml.safe_load((rt.ROOT/"parking.yaml").read_text())["arms"])
    names=list(rt.CONFIG["arms"])+[f"K{x:03d}" for x in range(40,101)]
    tasks=[(n,p) for p in (0,1) for n in names]
    metrics=pd.read_csv(rt.OUT/"account_metrics.csv").set_index(["phase","arm"],verify_integrity=True)
    assert set(metrics.index)=={(p,n) for n,p in tasks}
    dates=rt.engine.parent.DAYS
    dates=dates[(dates>=rt.CONFIG["start"])&(dates<=rt.CONFIG["terminal_open"])]
    market=rt.engine.native.load_market()
    sectors=sector_panel(rt.engine.parent.DAYS,market.symbols)
    with mp.get_context("fork").Pool(9) as workers:
        rows=list(workers.imap_unordered(verify_one,tasks,chunksize=2))
    table=pd.DataFrame(rows).sort_values(["phase","arm"])
    table.to_csv(rt.OUT/"independent_checks.csv",index=False)
    assert table.shares.eq(0).all() and table[["cash","claims","stock","fees","nav","etf_nav_error"]].max().max()<.005
    annual=pd.read_csv(rt.OUT/"annual.csv")
    assert len(annual)==len(tasks)*6 and annual.groupby(["phase","arm"]).size().eq(6).all()
    matched=pd.read_csv(rt.OUT/"exposure_matched.csv")
    assert len(matched)==len(rt.CONFIG["arms"])*2*3
    for row in matched.itertuples():
        col=row.window+"_mean_stock"
        actual=metrics.at[(row.phase,row.arm),col]
        fixed=metrics.loc[row.phase,col].filter(regex="^K")
        assert (fixed-actual).abs().idxmin()==row.matched
    summary=dict(complete_accounts=len(tasks),core_accounts=224,additional_parking_accounts=8,
                 registrations=[rt.engine.digest(rt.ROOT/k) for k in ("registration.sha256","parking-registration.sha256")],
                 audited_file_refs=int(table.verified_files.sum()),exact_EP51_books=int(table.exact_parent_tables.gt(0).sum()),
                 max_share_error=int(table.shares.max()),max_CNY_error=float(table[["cash","claims","stock","fees","nav","etf_nav_error"]].max().max()),
                 account_years=len(annual),sessions_per_book=len(dates),matched_comparisons=len(matched),
                 outside_half_pp=int((~matched.within_half_pp).sum()))
    rt.engine.jsonwrite(rt.OUT/"completion.json",summary)
    print(json.dumps(summary))

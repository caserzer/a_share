"""Atomic account shards. A cohort's eligibility, implementation and inputs are sealed before replay."""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from multiprocessing import get_context
from tempfile import TemporaryDirectory
from env54 import *

def frame(rows,fields):
    return pd.DataFrame.from_records(rows,columns=fields.split())

def account(task):
    arm,ph=task
    dest=folder(arm,ph)
    if dest.exists():
        receipt=json.loads((dest/"receipt.json").read_text())
        assert receipt["seal_sha256"]==SEAL and all(digest(dest/k)==v for k,v in receipt["files"].items())
        return
    if arm in CFG["primary"] or arm in TEN_CASH:
        book=historical_book(CTX,CFG,arm,ph)
    else:
        from variants import Variant
        book=Variant(CTX,CFG,arm,ph)
    stock=book.stock;rs=stock.rs
    for i in range(A,B+1): book.step(i)
    schema=rt.engine.SCHEMA|rt.engine.EXTRA
    f={k:frame(stock.log[k],schema[k]) for k in rt.TABLES}
    f["stock_daily"]=f["daily"]
    f["daily"]=frame(book.log["daily"],schema["daily"])
    if getattr(book,"fund",None) is not None: f["daily"]["etf_value"]=[v["fund_value"] for v in book.fund.daily]
    f["corridor_tranches"]=frame(stock.log["corridor_tranches"],"i p direction cents tranche")
    f["corridor_transfers"]=f["transfers"].copy()
    for k,cols in {"requests":"i request_id equity_fraction request","deposits":"i request_id leg sleeve cents",
                   "balances":"i ridge h5 locked","locks":"i leg sleeve cents"}.items():
        f["parking_"+k]=frame(book.log["parking_"+k],cols)
    fields="request_id assigned_session leg sleeve cents"
    f["parking_assignments"]=frame([asdict(v) for v in book.log["parking_assignments"]],fields)
    pays=f["parking_payments"]=frame([asdict(x.claim)|dict(paid_session=x.paid_session,paid_sleeve=x.paid_sleeve,wait=x.waiting_sessions)
                                       for x in book.log["parking_payments"]],fields+" paid_session paid_sleeve wait")
    cens=f["parking_censored"]=frame([asdict(x)|dict(age=age) for x,age in book.log["parking_censored"]],fields+" age")
    dep=f["parking_deposits"]
    moves=[(x.i,x.sleeve+(rs if x.leg=="h5" else 0),"withheld",x.cents) for x in dep.itertuples()]
    moves.extend((x.paid_session,x.paid_sleeve+(rs if x.leg=="h5" else 0),"released",x.cents) for x in pays.itertuples())
    f["internal_transfers"]=frame(book.log["internal_transfers"],"i p event cents")
    f["internal_balances"]=frame(book.log["internal_balances"],"i p cents")
    f["transfers"]=pd.concat([f["transfers"],frame(moves,schema["transfers"]),f["internal_transfers"]],ignore_index=True).sort_values(["i","p"],kind="stable").reset_index(drop=True)
    f["control"]=f["parking_requests"][["i","equity_fraction"]].rename(columns={"equity_fraction":"target_eq"})
    f["control"]["signal_date"]=DAYS[f["control"].i-1].strftime("%Y-%m-%d")
    errors=rt.audit(stock,f|dict(daily=f["stock_daily"]))
    assignments=f["parking_assignments"]
    net=assignments.groupby("request_id").cents.sum().subtract(pays.groupby("request_id").cents.sum(),fill_value=0).subtract(cens.groupby("request_id").cents.sum(),fill_value=0)
    assert net.eq(0).all()
    bal=f["parking_balances"].set_index("i")
    owe=assignments.groupby("assigned_session").cents.sum().sub(pays.groupby("paid_session").cents.sum(),fill_value=0).reindex(bal.index,fill_value=0).cumsum()
    np.testing.assert_array_equal(owe,bal.locked)
    np.testing.assert_array_equal(f["parking_locks"].groupby("i").cents.sum().reindex(bal.index,fill_value=0),bal.locked)
    if getattr(book,"fund",None) is not None: f.update(book.fund.frames())
    else:
        outstanding=dep.groupby("i").cents.sum().sub(pays.groupby("paid_session").cents.sum(),fill_value=0).reindex(bal.index,fill_value=0).cumsum()
        np.testing.assert_array_equal(outstanding,bal.sum(axis=1))
    d=f["daily"]
    np.testing.assert_allclose(d.nav,d.cash+d.stock_value+d.receivable+d.get("etf_value",0),atol=.005,rtol=0)
    np.testing.assert_allclose(d.nav-f["stock_daily"].nav,bal.sum(axis=1)/100,atol=.005,rtol=0)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage=Path(temp)/arm;stage.mkdir();files={}
        for k,v in f.items():
            path=stage/(k+".parquet");v.to_parquet(path,index=False,compression="zstd");files[path.name]=digest(path)
        jsonout(stage/"receipt.json",dict(name=arm,phase=ph,days=len(d),stock_audit=errors,seal_sha256=SEAL,
                                         registration=digest(ROOT/"registration.sha256"),files=files))
        stage.rename(dest)
    print(arm,ph,"reconciled",flush=True)

def launch(label,arms):
    global SEAL,CTX
    assert len(arms)==len(set(arms)) and all(n in CFG["primary"] or n in CFG["conditional"] for n in arms)
    paths=[ROOT/"registration.sha256",Path(__file__),RUN/"code/env54.py",OUT/"control_parity.csv",
           OUT/"D1_reconciliation.csv",OUT/"D2_groups.csv",OUT/"D3_gates.json",OUT/"D45_gates.json"]
    if any(n not in CFG["primary"] for n in arms):
        paths.append(OUT/(label+"_eligibility.json"))
        allowed=json.loads(paths[-1].read_text())
        assert set(arms)=={n for n,s in allowed.items() if s["status"]=="ELIGIBLE"}
        for n in arms:
            rule=CFG["conditional"][n]
            for base in (rule["control"],*rule.get("requires",())):
                for p in (0,1): paths.append(folder(base,p)/"receipt.json")
    else: assert set(arms)==set(CFG["primary"])
    if any(n not in CFG["primary"] and n not in TEN_CASH for n in arms):
        paths.extend([RUN/"code/variants.py",RUN/"code/treasury.py"])
    content=dict(arms=arms,phases=[0,1],inputs={str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p.relative_to(ROOT.parent)):digest(p) for p in paths})
    comp=RUN/"seals";comp.mkdir(exist_ok=True)
    path=comp/(label+".json")
    if path.exists(): assert json.loads(path.read_text())==content
    else: jsonout(path,content)
    SEAL=digest(path)
    if not arms: return
    CTX=rt.engine.context()
    with ProcessPoolExecutor(min(6,len(arms)*2),mp_context=get_context("fork")) as pool:
        list(pool.map(account,[(n,p) for n in arms for p in (0,1)]))

if __name__=="__main__":
    launch(sys.argv[1],sys.argv[2:])

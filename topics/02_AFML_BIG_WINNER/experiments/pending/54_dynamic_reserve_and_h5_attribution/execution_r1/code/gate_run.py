"""Apply the registered conditional graph, including concentration and fund data gates."""
from env54 import *
from settle import launch
from funds52 import FundMarket

STAGES={"first":["LAG10","SEMI20","RIDGE_ONLY","POSTSALE","DONOR_MEAN","INTRA_BAND","TEN_DRIFT"],
        "corridor":["TEN_CORRIDOR"],"transfer":["TEN_CAP","TEN_DONOR","TEN_INTRA","TEN_SEMI","TEN_RIDGE","TEN_BOND","TEN_CREDIT"],
        "combination":["TEN_CAP_BOND"]}

def credit(name,ph):
    p=read(name,ph,"parking_payments")
    return int(p.groupby(["paid_session","leg","paid_sleeve"]).cents.sum().max())

def concentration(name,ph):
    rs=10 if name.startswith("TEN_") else 5
    s=read(name,ph,"sleeves");s=s[(s.p>=rs)&(s.i<B)].copy()
    s["value"]=s.cash+s.earmark+s.receivable+s.stock_value
    locks=read(name,ph,"parking_locks");locks=locks[locks.leg=="h5"].copy()
    locks["p"]=locks.sleeve+rs
    s=s.join((locks.dropna(subset=["sleeve"]).groupby(["i","p"]).cents.sum()/100).rename("owned"),on=["i","p"])
    s.value+=s.owned.fillna(0)
    val=s.groupby("i").value
    only=locks[locks.sleeve.isna()].groupby("i").cents.sum()/100
    return float((val.max()*5/val.sum().add(only,fill_value=0).reindex(val.sum().index)).mean())

def check(n,decisions):
    spec=CFG["conditional"][n]; gate=spec["gate"]
    detail={"gate":gate,"direct_control":spec["control"]}
    inputs={**json.loads((OUT/"D3_gates.json").read_text()),**json.loads((OUT/"D45_gates.json").read_text())}
    deps=[spec["control"],*spec.get("requires",())]
    for dep in deps:
        if not all((folder(dep,p)/"receipt.json").exists() for p in (0,1)):
            if dep not in decisions: raise ValueError(f"Run prerequisite {dep} before {n}")
            return detail|{"status":decisions[dep]["status"],"reason":"prerequisite_"+dep}
    if gate in inputs: return detail|{"status":inputs[gate],"reason":"D3" if gate in ("timing","downside","asymmetric") else "D4" if gate=="sale_cash" else "D5"}
    if gate=="primary_reconciled":
        assert all((folder(a,p)/"receipt.json").is_file() for a in CFG["primary"] for p in (0,1))
    if gate in ("primary_reconciled","control_reconciled"): return detail|dict(status="ELIGIBLE",reason=gate)
    if gate=="fund_inputs":
        try: cov=FundMarket(DAYS[A-1:B+1],(spec["changes"]["asset"],)).coverage[0]
        except (AssertionError,KeyError,ValueError,FileNotFoundError) as e: return detail|dict(status="BLOCKED_DATA",reason=str(e))
        return detail|dict(status="ELIGIBLE",reason="price_volume_distributions_reconciled",coverage=cov)
    metric=credit if gate=="cap_transfer" else concentration
    base={"cap_transfer":"CAP125","donor_transfer":"DONOR_MEAN","internal_transfer":"INTRA_BAND"}[gate]
    candidate=[metric(base,p) for p in (0,1)];old=[metric("P_LEG",p) for p in (0,1)]
    return detail|dict(status="ELIGIBLE" if all(a<b for a,b in zip(candidate,old)) else "GATE_NOT_MET",
                       reason=metric.__name__,five_sleeve=candidate,reference=old)

def main(label):
    decisions={}
    for stage,arms in STAGES.items():
        if stage==label: break
        decisions.update(json.loads((OUT/(stage+"_eligibility.json")).read_text()))
    rows={n:check(n,decisions) for n in STAGES[label]}
    file=OUT/(label+"_eligibility.json")
    if file.exists(): assert json.loads(file.read_text())==rows
    else: jsonout(file,rows)
    launch(label,[n for n,r in rows.items() if r["status"]=="ELIGIBLE"])

if __name__=="__main__": main(sys.argv[1])

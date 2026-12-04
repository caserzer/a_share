"""Close delivery A, validate each historical shard and freeze the extension cohort before scoring."""
from env54 import *
from measure54 import inventory

def main():
    names,gates=inventory()
    selected=list(dict.fromkeys(["P_LEG","P_SLEEVE",*names,*[CFG["conditional"][n]["control"] for n in names if n in CFG["conditional"]]]))
    fields=[]
    for n in selected:
        for ph in (0,1):
            base=folder(n,ph);journal=json.loads((base/"receipt.json").read_text())
            if n in names:
                for k,v in journal["files"].items(): assert digest(base/k)==v
            f=read(n,ph,"daily")
            assert len(f)==1391 and f.i.tolist()==list(range(A,B+1))
            np.testing.assert_allclose(f.nav,f.cash+f.receivable+f.stock_value+f.get("etf_value",0),atol=.005,rtol=0)
            fields.append(dict(arm=n,phase=ph,receipt=digest(base/"receipt.json")))
    d=pd.read_csv(OUT/"paired.csv");ms=pd.read_csv(OUT/"monthly_paired.csv")
    assert len(d)*68==len(ms) and np.all(ms.groupby(["phase","candidate","control"]).size()==68)
    assert len(d[d.category=="external"])==len([n for n in names if n.startswith("TEN_")])*6
    assert len(pd.read_csv(OUT/"conditional_items.csv"))==32 and len(pd.read_csv(OUT/"annual.csv"))==300
    code=RUN/"code"
    files=[ROOT/"registration.sha256",*[OUT/x for x in ("conditional_items.csv","account_metrics.csv","annual.csv","segments.csv","market_windows.csv","paired.csv","monthly_paired.csv","leg_pnl.csv","funding_metrics.csv","fund_outcomes.csv","D1_reconciliation.csv","D1_sensitivity.csv","D1_lots.parquet","control_parity.csv","request_outcomes.parquet","sleeve_concentration.parquet","daily_credits.parquet","stock_friction.csv","daily_accounts.parquet","D4_postsale_windows.csv","interactions.csv")],
            *sorted((OUT/"diagnostics").glob("*")),*sorted(p for p in (RUN/"seals").glob("*.json") if p.stem in {"primary","first","corridor","transfer","combination","postsale_fix"}),
            *[code/(s+".py") for s in ("env54","attribution","baskets","controls","rotation_check","funding_diagnostics","settle","variants","postsale","treasury","gate_run","measure54","funding54","seal_history")]]
    for k in ("ridge_frozen_weights","h5_frozen_weights","pool_and_gates","joint_universe","ridge_scoring","h5_scoring","ridge_features","h5_ranks","ridge_ranks"):files.append((ROOT/CFG["sources"][k]).resolve())
    e44=next(ROOT.parent.glob("44_*"))/"outputs"
    files.extend(e44/p for p in ["features/r78/300.parquet","features/alpha101/300.parquet","features/r78/states.parquet","signals/alpha101/h5/daily_training_factor_ic.parquet"])
    record=dict(status="RECONCILED",start=str(DAYS[A].date()),terminal_open=str(DAYS[B].date()),new_books=len(names)*2,
                gate_rows=gates,selected=selected,receipts=fields,monthly_pairs=len(d),paired_months=len(ms),
                files={str(x.relative_to(ROOT.parent)):digest(x) for x in files})
    path=RUN/"seals/history_A.json"
    if path.exists():assert json.loads(path.read_text())==record
    else:jsonout(path,record)
    print(len(selected),"extension rules frozen",digest(path),flush=True)
if __name__=="__main__":main()

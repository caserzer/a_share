"""Read-only independent checks against the signed inputs, completed native ledgers and report inventory."""
import re
from env54 import *
from extended_market import EXT,days

def verify_manifest():
    manifest=RUN/"delivery.sha256"
    expected={}
    for line in manifest.read_text().splitlines():
        h,p=line.split("  ",1)
        assert p not in expected and (RUN/p).resolve().is_relative_to(RUN)
        expected[p]=h
    actual={str(p.relative_to(RUN)) for p in RUN.rglob("*") if p.is_file() and p!=manifest and "__pycache__" not in p.parts}
    assert set(expected)==actual,(set(expected)-actual,actual-set(expected))
    for k,h in expected.items():assert digest(RUN/k)==h,k
    return len(actual)
def books():
    h=json.loads((RUN/"seals/history_A.json").read_text())
    for path,sha in h["files"].items():assert digest(ROOT.parent/path)==sha,path
    for s in ("feature_inputs","scoring_inputs","scoring_inputs_v2"):
        obj=json.loads((RUN/"seals"/(s+".json")).read_text())
        for path,sha in obj.get("files",obj.get("input_files",{})).items():assert digest(ROOT.parent/path)==sha,path
    rec=json.loads((RUN/"seals/extension_delivery.json").read_text())
    assert rec["projection"]==digest(RUN/"seals/merger_projection.json") and rec["history_A"]==digest(RUN/"seals/history_A.json")
    sig=json.loads((RUN/"seals/merger_projection.json").read_text());assert sig["implementation"]==digest(RUN/"code/merger_replay.py")
    gates=pd.read_csv(OUT/"conditional_items.csv").set_index(["arm","phase"]);a_metrics=pd.read_csv(OUT/"account_metrics.csv").set_index(["arm","phase"])
    b_metrics=pd.read_csv(EXT/"account_metrics.csv").set_index(["arm","phase"]);fc=pd.read_csv(RUN/"forward/streams.csv")
    assert len(gates)==32 and gates.status.eq("EXECUTED").sum()==26 and gates.status.eq("GATE_NOT_MET").sum()==6
    assert len(h["selected"])==20 and len(h["receipts"])==40 and len(b_metrics)==40
    assert set(gates[gates.status=="GATE_NOT_MET"].reset_index().arm)=={"LAG10","RIDGE_ONLY","TEN_RIDGE"}
    native={digest(p) for p in (RUN/"seals").glob("*.json")};ndays=days()
    allnew=set(CFG["primary"])|set(gates[gates.status=="EXECUTED"].reset_index().arm)
    assert len(allnew)==17
    for n in allnew:
        for ph in (0,1):
            dir=folder(n,ph);book=json.loads((dir/"receipt.json").read_text())
            assert book["days"]==1391 and book["seal_sha256"] in native and max(book["stock_audit"].values())<.005 and book["stock_audit"]["shares"]==0
            for f,hv in book["files"].items():assert digest(dir/f)==hv
            d=read(n,ph,"daily")
            assert len(d)==1391 and list(d.i)==list(range(A,B+1))
            vals=np.r_[CAP,d.nav];dd=(1-vals/np.maximum.accumulate(vals)).max()
            row=a_metrics.loc[n,ph];np.testing.assert_allclose([row.net,row.full_mdd],[vals[-1]/CAP-1,dd],rtol=0,atol=1e-11)
    assert len(pd.read_csv(OUT/"paired.csv"))==102 and len(pd.read_csv(OUT/"monthly_paired.csv"))==6936
    cut=pd.read_csv(OUT/"request_cutoff_checks.csv")
    assert len(cut)==3*38 and (cut.assigned_cents-cut.paid_cents==cut.locked_cents).all()
    assert pd.read_csv(OUT/"D1_reconciliation.csv").unassigned_pnl.abs().max()<.005
    assert pd.read_csv(OUT/"D2_full_groups.csv").groupby("phase").complete.sum().to_dict()=={0:1382,1:1382}
    assert pd.read_csv(OUT/"D2_multi_distribution_check.csv").affected_D3_selected.sum()==0
    sep=json.loads((OUT/"september_parity.json").read_text());assert sep["status"]=="PASS" and sep["sealed_rows"]==6217 and not any(v for k,v in sep.items() if k not in {"status","sealed_rows"})
    for ph in (0,1):
        for n in h["selected"]:
            dest=EXT/"books"/f"p{ph}"/n;rp=dest/"receipt.json";b=json.loads(rp.read_text())
            assert digest(rp)==rec["receipts"][f"p{ph}/{n}"] and b["seal"]==digest(RUN/"seals/extension_run.json")
            assert b["audit"]["shares"]==0 and max(b["audit"].values())<.005
            for f,hv in b["files"].items():assert digest(dest/f)==hv
            d=pd.read_parquet(dest/"daily.parquet").set_index("i");v=d.nav.loc[B:].to_numpy()
            assert len(v)==40 and pd.Timestamp(d.date.iloc[-1])==pd.Timestamp(CFG["registered_on"])
            e=b_metrics.loc[n,ph];np.testing.assert_allclose([e.extension_net,e.mdd,e.fill],
                [v[-1]/v[0]-1,(1-v/np.maximum.accumulate(v)).max(),d.loc[B+1:,"matched"].sum()/d.loc[B+1:,"plan"].sum()],atol=1e-10,rtol=0)
    px=pd.read_csv(EXT/"prefix_checks.csv");assert len(px)==830 and px.rows.sum()==10296984 and px.status.eq("PASS").all()
    extra=pd.read_csv(EXT/"merger_shares.csv");assert (extra.received_cicc_shares==extra.combined_expected).all()
    assert len(fc)==24 and not fc.duplicated(["arm","phase","track"]).any() and fc.status.eq("FORWARD_PENDING").all()
    assert fc.preopen_receipts.sum()==fc.after_close_receipts.sum()==0 and fc.eligible_from.eq("2026-12-07").all()
    for row in fc[fc.track=="continuous"].itertuples():
        path=RUN/"forward"/f"{row.arm}_p{row.phase}_continuous.json";assert digest(path)==row.continuous_snapshot
        snap=json.loads(path.read_text());assert abs(snap["state"]["nav"]-row.starting_nav)<.005
    for name in ("REPORT.md","HISTORICAL.md"):
        links=re.findall(r"\]\(([^)]+)\)",(RUN/name).read_text())
        for ref in links:
            if not ref.startswith("https://"):assert (RUN/ref).exists(),(name,ref)
    return len(allnew)*2,len(b_metrics),len(fc)
if __name__=="__main__":
    files=verify_manifest();new,extended,forward=books()
    print(f"EP54 verified {files} delivery files; {new} new historical books; {extended} reconciled extension books; {forward} pending forward streams")

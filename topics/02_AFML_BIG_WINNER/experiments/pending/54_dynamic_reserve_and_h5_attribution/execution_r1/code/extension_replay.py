"""Verify every selected prefix before the single full-cohort extension; save row-level overlap evidence."""
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from tempfile import TemporaryDirectory
from extension_book import *
SLOTS=("daily","stock_daily","sleeves","custody","flows","orders","actions","budgets","selections","corridor","transfers",
       "parking_locks","parking_balances","parking_requests","parking_assignments","parking_payments","parking_deposits",
       "internal_transfers","internal_balances","corridor_transfers","corridor_tranches","treasury","treasury_orders","treasury_events","treasury_transfers","treasury_positions")
def time_col(f):
    return next(k for k in ["i","paid_session","assigned_session"] if k in f)
def canonical(t):
    x=t.copy()
    for c in x:
        if pd.api.types.is_numeric_dtype(x[c]) and not pd.api.types.is_bool_dtype(x[c]):
            x[c]=pd.to_numeric(x[c],errors="raise").astype("float64").round(7)
    if len(x):x=x.sort_values(list(x.columns),kind="stable",na_position="first")
    return x.reset_index(drop=True)
def compare(arm,ph,f,prefix,full):
    checks=[];deltas=[];end=B-1 if full else prefix
    for k in SLOTS:
        src=folder(arm,ph)/(k+".parquet")
        if k not in f or not src.exists():continue
        v=f[k];old=pd.read_parquet(src);dates=time_col(old);cols=list(old.columns)
        if k in ("daily","stock_daily") and "etf_value" in v and "etf_value" not in cols: cols.append("etf_value");old=old.assign(etf_value=0.)
        if "etf_value" in cols and "etf_value" not in v:v=v.assign(etf_value=0.)
        if set(cols)-set(v.columns):raise ValueError((arm,ph,k,cols,list(v.columns)))
        if not full:
            u=old.loc[old[dates]<=end,cols];w=v.loc[v[dates]<=end,cols]
            pd.testing.assert_frame_equal(canonical(u),canonical(w),check_dtype=False,check_exact=False,atol=.00000011,rtol=0,
                                          obj=f"{arm}/{ph}/{k}")
            checks.append(dict(arm=arm,phase=ph,table=k,rows=len(u),status="PASS",through=str(IDX[end].date())))
        else:
            mask=lambda t:(t[dates]>prefix)&(t[dates]<=end)
            u=canonical(old.loc[mask(old),cols]);w=canonical(v.loc[mask(v),cols])
            # Preserve complete original and extended values for every unmatched row, including duplicates.
            def signatures(data):
                s=data.astype("string").fillna("<NA>")
                return pd.util.hash_pandas_object(s,index=False).astype("uint64").groupby(level=0).first()
            def with_key(data):
                sig=signatures(data)
                g=data.copy();g.index=pd.MultiIndex.from_arrays([sig,sig.groupby(sig).cumcount()])
                return g
            u,w=with_key(u),with_key(w)
            for label,side,other in [("sealed",u,w),("extended",w,u)]:
                unmatched=side.loc[~side.index.isin(other.index)].reset_index(drop=True)
                if len(unmatched):
                    for record in unmatched.to_dict("records"):
                        deltas.append(dict(table=k,side=label,i=int(record[dates]),row=json.dumps(record,ensure_ascii=False,default=str)))
    return checks,deltas

def worker(task):
    arm,ph=task;ctx,vol,sig,fund=ARGS
    b,st=make(arm,ph,ctx,vol,sig,fund,IDX,END_I);final=END_I if FULL else PREFIX
    base=EXT/("books" if FULL else "prefix")/f"p{ph}"/arm
    if (base/"receipt.json").is_file():
        receipt=json.loads((base/"receipt.json").read_text());assert receipt["seal"]==SEAL
        for k,v in receipt["files"].items():assert digest(base/k)==v
        return
    open_value=None
    for i in range(A,final+1):
        if FULL and i==B:open_value=opening(b,st,i,IDX[i])
        b.step(i)
    f=frames(arm,b,st)
    checks,diffs=compare(arm,ph,f,PREFIX,FULL)
    base.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=base.parent) as folder_temp:
        temp=Path(folder_temp)/arm;temp.mkdir()
        if FULL:
            errs=continuous_audit(f,st,END_I)
            snap=read(arm,ph,"daily");new=f["daily"]
            lhs=snap.set_index("i").nav.rename("sealed_nav");rhs=new.set_index("i").nav.rename("extended_nav")
            gap=pd.concat([lhs,rhs],axis=1).loc[PREFIX+1:B].copy()
            gap.loc[B,"extended_nav"]=open_value;gap["gap"]=gap.extended_nav-gap.sealed_nav
            gap["date"]=IDX[gap.index];gap["mark"]=np.where(gap.index==B,"open","close");gap.to_csv(temp/"overlap_daily.csv")
            pd.DataFrame(diffs,columns=["table","side","i","row"]).to_parquet(temp/"overlap_ledger_differences.parquet",index=False,compression="zstd")
            for k,v in f.items():
                if k!="daily":v=v.loc[v[time_col(v)]>PREFIX]
                v.to_parquet(temp/(k+".parquet"),index=False,compression="zstd")
            if b is not st:
                a1=f["parking_assignments"].groupby("request_id").cents.sum()
                p=f["parking_payments"].groupby("request_id").cents.sum()
                debt=pd.DataFrame([asdict(c)|dict(age=END_I-c.assigned_session) for c in b.state.unpaid],
                                  columns="request_id assigned_session leg sleeve cents age".split())
                owed=debt.groupby("request_id").cents.sum()
                assert a1.sub(p,fill_value=0).sub(owed,fill_value=0).eq(0).all()
                assert f["parking_balances"].iloc[-1].locked==debt.cents.sum()
                debt.to_parquet(temp/"unpaid_at_close.parquet",index=False)
            state=dict(close=str(IDX[END_I].date()),nav=float(new.nav.iloc[-1]),cash=st.cash.tolist(),claims=st.claims.tolist(),
                       holdings=[dict(p=int(p),j=int(j),instrument=st.m.symbols[j],shares=int(st.pos[p,j]),pending=int(st.pending[p,j]),due=int(st.due[p,j]))
                                 for p,j in zip(*np.where(st.pos+st.pending))],corridor=asdict(st.corridor),
                       dated_pay={str(k):[(int(j),np.asarray(v).tolist()) for j,v in li] for k,li in st.pay.items() if int(k)>END_I},
                       dated_listing={str(k):[(int(j),np.asarray(v).tolist()) for j,v in li] for k,li in st.listing.items() if int(k)>END_I},
                       record_source="replay from inception using the sealed inputs and journals")
            if b is not st: state.update(parking=asdict(b.state),internal=getattr(b,"internal",np.array([])).tolist())
            jsonout(temp/"state_at_close.json",state)
            extra=dict(audit=errs,transition_open=open_value,terminal=str(IDX[END_I].date()),overlap_rows=len(diffs))
        else:
            pd.DataFrame(checks).to_csv(temp/"checks.csv",index=False)
            extra=dict(through=str(IDX[PREFIX].date()),tables=len(checks))
        files={p.name:digest(p) for p in temp.iterdir()}
        jsonout(temp/"receipt.json",dict(arm=arm,phase=ph,seal=SEAL,files=files)|extra)
        temp.rename(base)
    print("extension" if FULL else "prefix",arm,ph,"reconciled",flush=True)
def main(mode):
    global IDX,END_I,PREFIX,ARGS,FULL,SEAL
    assert mode in ("prefix","run");FULL=mode=="run"
    h=json.loads((RUN/"seals/history_A.json").read_text())
    paths=[RUN/"seals/history_A.json",RUN/"seals/feature_inputs.json",RUN/"seals/scoring_complete_inputs.json",
           EXT/"frozen_ranks.parquet",EXT/"implemented_actions.parquet",EXT/"missing_active_quotes.csv",EXT/"unresolved_actions.csv",
           EXT/"h5_q4_overlap.parquet",EXT/"native_extension_market.pkl.gz",RUN/"code/extension_book.py",Path(__file__)]
    assert pd.read_csv(EXT/"missing_active_quotes.csv").empty and pd.read_csv(EXT/"unresolved_actions.csv").empty
    if FULL:
        for n in h["selected"]:
            for ph in (0,1):
                rec=EXT/"prefix"/f"p{ph}"/n/"receipt.json";assert rec.is_file()
                assert json.loads(rec.read_text())["tables"]>=10
                paths.append(rec)
    seal=RUN/"seals"/("extension_run.json" if FULL else "extension_prefix.json")
    record=dict(accounts=h["selected"],phases=[0,1],files={str(p.relative_to(RUN)):digest(p) for p in paths},
                cutoff=CFG["registered_on"],stage=mode)
    if seal.exists():assert json.loads(seal.read_text())==record
    else:jsonout(seal,record)
    SEAL=digest(seal);IDX,END_I,PREFIX,*ARGS=inputs()
    tasks=[(n,p) for n in h["selected"] for p in (0,1)]
    with ProcessPoolExecutor(6,mp_context=get_context("fork")) as work:list(work.map(worker,tasks))
if __name__=="__main__":main(sys.argv[1])

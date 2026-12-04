"""Apply the frozen EP47 valuation bridge and independently pool integer shares per absorbed issuer."""
from extended_market import *
import extension_book
import execute_extension
import extension_replay as replay
from books50 import Book as NativeBook
from fractions import Fraction
ORIGINAL=replay.inputs
OVERNIGHT=NativeBook.overnight
TERMS=(("SH601059",5210),("SH601198",4376))
def extend():
    idx,end,prefix,ctx,*rest=ORIGINAL()
    market=ctx[0];start=idx.get_loc(pd.Timestamp("2026-10-19"));listing=idx.get_loc(pd.Timestamp("2026-10-29"))
    receiver=market.symbols.get_loc("SH601995")
    market.ep54_conversion_day=listing;market.ep54_successions=[]
    for name,bp in TERMS:
        if name not in market.symbols:continue
        old=market.symbols.get_loc(name)
        assert not market.active_close[start:listing+1,old].any()
        assert np.isfinite(market.op[start:listing+1,receiver]).all() and np.isfinite(market.cl[start:listing+1,receiver]).all()
        market.op[start:listing,old]=market.op[start:listing,receiver]*(bp/10000)
        market.cl[start:listing,old]=market.cl[start:listing,receiver]*(bp/10000)
        market.ep54_successions.append((old,receiver,bp))
    assert listing not in market.conversions
    return idx,end,prefix,ctx,*rest

def overnight(st):
    m=st.m
    if st.i==getattr(m,"ep54_conversion_day",None):
        for old,new,bp in m.ep54_successions:
            shares=st.pos[:,old].copy()
            if not shares.any():continue
            qty=int(shares.sum())*bp//10000
            credit=rt.engine.parent.allocate(qty,shares).astype(int)
            assert credit.sum()==qty and st.pending[:,old].sum()==0
            st.pos[:,new]+=credit;st.due[:,new]=np.where(shares,np.maximum(st.due[:,new],st.due[:,old]),st.due[:,new])
            st.pos[:,old]=0
            for p in np.flatnonzero(shares):st.log["actions"].append((st.i,p,old,"conversion_out",-shares[p]))
            for p in np.flatnonzero(credit):st.log["actions"].append((st.i,p,new,"conversion_in",credit[p]))
    return OVERNIGHT(st)
def main():
    rec=json.loads((EXT/"merger_sources/notices.json").read_text())
    for row,label in zip(rec,["xinda","dongxing","listing"]): assert digest(EXT/"merger_sources"/(label+".pdf"))==row["sha256"]
    seal=RUN/"seals/merger_projection.json"
    record=dict(earlier_unblinding=digest(RUN/"seals/extension_unblinding.json"),earlier_run=digest(RUN/"seals/extension_run.json"),
                cause="unpriced SH601059 on 2026-10-19; no earlier completed account shards",
                affected_inputs="dated corporate-action and custody bridge only",cohort=digest(RUN/"seals/history_A.json"),
                implementation=digest(Path(__file__)),issuer_notices={r["source"]:r["sha256"] for r in rec},
                terms=dict(TERMS),receiver="SH601995",record_date="2026-10-16",delist="2026-10-19",listing="2026-10-29",
                original_corporate_action_contract=digest(next(ROOT.parent.glob("47_*/execution_r2/code/broker47.py"))))
    if seal.exists():assert json.loads(seal.read_text())==record
    else:
        assert not list((EXT/"books").glob("p*/*/receipt.json"))
        jsonout(seal,record)
    replay.inputs=extend;NativeBook.overnight=overnight
    execute_extension.main("run")
if __name__=="__main__":main()

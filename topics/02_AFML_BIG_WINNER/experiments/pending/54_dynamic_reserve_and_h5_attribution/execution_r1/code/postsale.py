"""P00 returns are paid immediately to today's scheduled sleeves; original-leg locks do not apply."""
from dataclasses import replace
from env54 import *
import variants
from settle import launch

class PostSale(variants.Variant):
    def open_day(self,i):
        st=self.stock
        self.slots={("ridge" if p<self.rs else "h5"):p for p in st.rotations(i)}
        self.local={k:p if k=="ridge" else p-self.rs for k,p in self.slots.items()}
        self.prior_leg_locks=dict.fromkeys(LEGS,0);self.remaining_room=[0]*len(st.cash)
        e=self.targets.at[i];self.request=cents((1-e)*self.nav-self.state.unassigned/100)
        req_id=f"{self.state.book_id}/{i}"
        refund=min(max(-self.request,0),self.state.unassigned) if self.slots else 0
        released=ep53.allocate_cents(refund,[cents(st.initial[self.slots[k]]) if k in self.slots else 0 for k in LEGS])
        cost_basis=ep53.allocate_cents(refund,self.state.outstanding)
        claims=[];pays=[];available={}
        for k,n in zip(LEGS,released):
            if k not in self.slots: continue
            p=self.slots[k]
            available[k]=max(0,int(np.floor(st.cash[p]*100+1e-7)))+n
            if n:
                claim=ep53.ReturnClaim(req_id,i,k,self.local[k],n)
                claims.append(claim);pays.append(ep53.Payment(claim,i,self.local[k]))
                st.cash[p]+=n/100
        state=ep53.ParkingState(self.state.book_id,tuple(x-y for x,y in zip(self.state.outstanding,cost_basis)),(),i)
        self.log["parking_requests"].append((i,req_id,e,self.request))
        return ep53.ParkingDay(state,req_id,self.request,tuple(claims),tuple(pays),{},available)

if __name__=="__main__":
    variants.Variant=PostSale
    result=json.loads((OUT/"first_eligibility.json").read_text())["POSTSALE"]
    assert result["status"]=="ELIGIBLE"
    record={"POSTSALE":result|dict(implementation=digest(Path(__file__)),correction="direct_P00_refund_no_original_leg_queue",
                                    superseded_seal=digest(RUN/"seals/first.json"))}
    path=OUT/"postsale_fix_eligibility.json"
    if path.exists(): assert json.loads(path.read_text())==record
    else: jsonout(path,record)
    launch("postsale_fix",["POSTSALE"])

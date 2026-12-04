"""Eligible EP54 variants. Stock executions stay in the frozen native two-step engine."""
from collections import Counter, defaultdict
from contextlib import nullcontext
from dataclasses import replace
from env54 import *
from contract54 import reserve_day, donor_capacity, internal_from_journals
from treasury import Treasury

class Variant:
    def __init__(self,ctx,config,arm,ph):
        self.spec=account_rules(config,arm);self.ph=ph;self.stock=stock_for_arm(ctx,config,arm,ph)
        st=self.stock;self.rs=st.rs;self.sw=seats(st.rs,ph)
        self.state=ep53.ParkingState(f"historical/{arm}/p{ph}")
        self.prior={"ridge":[cents(v) for v in st.cash[:self.rs]],"h5":[cents(v) for v in st.cash[self.rs:]]}
        self.nav=CAP;self.log=defaultdict(list);self.internal=np.zeros(len(st.cash),dtype=np.int64)
        self.fund=Treasury(self.spec["asset"]) if self.spec["asset"]!="CNY" else None
        self.targets=pd.read_csv(OUT/"D3_targets.csv",float_precision="round_trip").set_index("i")[self.spec["signal"]]
        if self.spec["signal"]=="sym20":
            v=benchmark().pct_change(fill_method=None).rolling(20).std(ddof=1)*np.sqrt(252)
            self.targets=pd.Series([min(1.,.13/s) if np.isfinite(s) and s>0 else 1. for s in v.reindex(DAYS[A-1:B-1])],
                                   index=range(A,B))
        if self.spec["internal_band"]:
            original_idle=st.idle
            st.idle=lambda:original_idle()+self.internal/100
            transfers=st.transfers
            def release(active,reserved):
                transfers(active,reserved)
                for p in active:
                    n=int(self.internal[p])
                    if n:
                        self.internal[p]=0;st.cash[p]+=n/100
                        self.log["internal_transfers"].append((st.i,p,"released",n))
            st.transfers=release

    def legroom(self,leg,local,limit,prior_debits=0):
        prior=self.prior[leg]; sw=self.sw[leg]
        return donor_capacity(prior[local],sum(prior)+self.prior_leg_locks[leg],sw[local],sum(sw),limit,prior_day_debits=prior_debits)

    def deposit(self,day,capacities):
        parts=ep53.allocate_cents(min(max(0,self.request),sum(capacities)),capacities)
        deposited={leg:n for leg,n in zip(LEGS,parts) if n}
        balances=tuple(x+y for x,y in zip(day.state.outstanding,parts))
        return replace(day,state=replace(day.state,outstanding=balances),deposited=deposited,
                       available={k:v-deposited.get(k,0) for k,v in day.available.items()})

    def open_day(self,i):
        st=self.stock;self.slots={("ridge" if p<self.rs else "h5"):p for p in st.rotations(i)}
        self.local={k:p if k=="ridge" else p-self.rs for k,p in self.slots.items()}
        opening={k:max(0,int(np.floor(st.cash[p]*100+1e-7))) for k,p in self.slots.items()}
        policies={k:self.spec[k] for k in LEGS}
        e=self.targets.at[i];self.request=cents((1-e)*self.nav-self.state.unassigned/100)
        req=self.request
        if self.fund: req=max(req,-self.fund.money)
        self.prior_leg_locks={k:sum(c.cents for c in self.state.unpaid if c.leg==k and c.sleeve is None) for k in LEGS}
        day=reserve_day(self.state,i,min(req,0),self.local,opening,self.sw,policies,prior_equity=self.prior)
        if self.spec["returns"]=="p00" and req<0:
            assert not self.state.unpaid
            amount=sum(x.cents for x in day.assigned)
            parts=ep53.allocate_cents(amount,[cents(st.initial[self.slots[k]]) if k in self.slots else 0 for k in LEGS])
            claims=tuple(ep53.ReturnClaim(day.request_id,i,k,self.local[k],n) for k,n in zip(LEGS,parts) if n)
            day=replace(day,assigned=claims,paid=tuple(ep53.Payment(x,i,x.sleeve) for x in claims),
                        available={k:v+parts[LEGS.index(k)] for k,v in opening.items()})
        if req>0 and self.spec["funding"]=="before_sale":
            caps=[day.available.get(k,0) for k in LEGS]
            if self.spec["donor"]=="above_mean":
                caps=[self.legroom(k,self.local[k],v) if k in self.local else 0 for k,v in zip(LEGS,caps)]
            if self.spec["contributions"]=="ridge_only": caps[1]=0
            day=self.deposit(day,caps)
        self.remaining_room=[0]*len(st.cash)
        for k,p in self.slots.items():
            st.cash[p]+=(day.available[k]-opening[k])/100
            if self.spec["donor"]=="above_mean":
                self.remaining_room[p]=self.legroom(k,self.local[k],sum(self.prior[k]),day.deposited.get(k,0))
        self.log["parking_requests"].append((i,day.request_id,e,self.request))
        return day

    def sell_hook(self,original,**kwargs):
        sold=original(**kwargs)
        cash=list(sold.confirmed_cash_cents);st=self.stock;i=st.i
        if self.spec["funding"]=="after_sale" and self.request>0:
            caps=[cash[self.slots[k]] if k in self.slots else 0 for k in LEGS]
            # Post-sale contributions are made once, even when initial opening cash was larger.
            weights=ep53.allocate_cents(min(self.request,sum(caps)),caps)
            dep={k:v for k,v in zip(LEGS,weights) if v}
            self.day=replace(self.day,deposited=dep,state=replace(self.day.state,
                outstanding=tuple(x+y for x,y in zip(self.day.state.outstanding,weights))))
            for k,n in dep.items(): cash[self.slots[k]]-=n
            st.cash_flow-=sum(weights)/100
        if self.spec["internal_band"]:
            deposits=[(i,self.day.request_id,k,self.local[k],n) for k,n in self.day.deposited.items()]
            for k,p in self.slots.items():
                if i<A+(10 if k=="ridge" else 5): continue
                parts=internal_from_journals(self.prior[k],self.sw[k],self.local[k],cash[p],self.prior_leg_locks[k],
                    session=i,leg=k,ridge_sleeves=self.rs,parking_deposits=deposits,stock_transfers=st.log["transfers"][self.cross_start:])
                n=sum(parts);cash[p]-=n
                if n:
                    off=0 if k=="ridge" else self.rs
                    self.internal[off:off+len(parts)]+=parts
                    self.log["internal_transfers"].append((i,p,"withheld",n))
        # Buy freezing and final cash clearing both use the same reduced confirmed cash.
        return replace(sold,confirmed_cash_cents=tuple(cash))

    def step(self,i):
        st=self.stock;self.day=None;self.request=0;self.cross_start=len(st.log["transfers"])
        if i<B: self.day=self.open_day(i)
        v1=rt.engine.fc._v1(); original=v1.settle_step1_expiring_sells
        adjust=(self.spec["internal_band"] or self.spec["funding"]=="after_sale") and i<B
        with rt.engine.override(v1,"settle_step1_expiring_sells",lambda **kw:self.sell_hook(original,**kw)) if adjust else nullcontext():
            if self.rs==10:
                st.step(i,parking=self.day.state if self.day else self.state,remaining_donor_room=getattr(self,"remaining_room",None))
            else: st.step(i)
        day=self.day
        if day:
            self.state=day.state
            self.log["parking_assignments"].extend(day.assigned);self.log["parking_payments"].extend(day.paid)
            self.log["parking_deposits"].extend((i,day.request_id,k,self.local[k],n) for k,n in day.deposited.items())
        if self.fund:
            owners=self.fund.settle(i,self.state.outstanding,day,self.request,i==B)
            self.state=replace(self.state,outstanding=owners)
        locks=Counter()
        for c in self.state.unpaid: locks[c.leg,c.sleeve]+=c.cents
        self.log["parking_locks"].extend((i,k,p,n) for (k,p),n in locks.items())
        self.log["internal_balances"].extend((i,p,int(n)) for p,n in enumerate(self.internal) if n)
        locked=sum(locks.values())
        self.log["parking_balances"].append((i,*self.state.outstanding,locked))
        row=list(st.log["daily"][-1]);row[2]+=(self.state.unassigned+locked)/100
        if self.fund:
            ft=self.fund.daily[-1]
            row[3]+=locked/100+ft["reserve_cash"];row[4]+=ft["fund_claims"];row[6]+=ft["fee_cents"]/100
            for j,key in ((7,"plan"),(8,"matched"),(9,"trades"),(10,"min_fees")): row[j]+=ft[key]
        else: row[3]+=(self.state.unassigned+locked)/100
        self.nav=row[2];self.log["daily"].append(tuple(row))
        for _,p,cash,earmark,claim,value in st.log["sleeves"][-len(st.cash):]:
            k,local=("ridge",p) if p<self.rs else ("h5",p-self.rs)
            self.prior[k][local]=cents(cash+earmark+claim+value)+locks[k,local]
        if i==B: self.log["parking_censored"].extend(self.state.pending_at(i))

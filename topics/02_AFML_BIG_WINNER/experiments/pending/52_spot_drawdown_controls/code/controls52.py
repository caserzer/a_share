"""Exposure budgets, list overlays and broker-level concentration constraints."""
from collections import defaultdict
from dataclasses import replace
import hashlib
import math

import numpy as np
import pandas as pd

import runtime52 as rt
from signals52 import correlation,rank_bucket
from proxy_marks51 import marked_stock


def vol_budget(sigma,target=.13):
    return min(1., target/sigma) if np.isfinite(sigma) and sigma>0 else 1.


def leg_rates(e,h):
    # Project the requested fractions onto the two unlevered nominal sleeves.
    h_value=np.clip(e*h,max(0.,e-.7),min(.3,e))
    return np.clip([(e-h_value)/.7,h_value/.3],0.,1.)


def dispersed(names,n):
    if n==0:
        return []
    return [names[(2*i+1)*len(names)//(2*n)] for i in range(n)]


def pairwise_correlations(sample, candidate, others):
    a=sample[:,candidate,None]
    b=sample[:,others]
    valid=np.isfinite(a)&np.isfinite(b)
    count=valid.sum(axis=0)
    x=np.where(valid,a,0)
    y=np.where(valid,b,0)
    divisor=np.maximum(count,1)
    xx=np.maximum(0,(x*x).sum(axis=0)-x.sum(axis=0)**2/divisor)
    yy=np.maximum(0,(y*y).sum(axis=0)-y.sum(axis=0)**2/divisor)
    denom=np.sqrt(xx*yy)
    out=np.full(len(others),np.nan)
    np.divide((x*y).sum(axis=0)-x.sum(axis=0)*y.sum(axis=0)/divisor,denom,
              out=out,where=(count>=30)&(denom>1e-15))
    return out


class ControlBook(rt.engine.Book):
    def __init__(self,ctx,inputs,name,phase):
        self.cfg=rt.spec(name)
        self.data=inputs
        self.shadow=inputs.shadow[phase]
        self.name=name
        stagger=self.cfg.get("stagger",False)
        super().__init__(ctx,"C_2step_proxy",phase,30,"drift",None,rs=10 if stagger else 5,
                         capped="budget" in self.cfg)
        if stagger:
            self.cash[:10]=[round(3500000*self.capacity(p)/75,2) for p in range(10)]
            self.cash[0]+=3500000-self.cash[:10].sum()
            self.initial=self.cash.copy()
        self.history=[rt.CAP]
        self.previous_e=1.
        self.carry=[0.,0.]
        self.control=[]
        self.choices_audit=[]
        self.concentration=[]
        self.recent_flow=defaultdict(dict)
        self.renewal=defaultdict(int)

    def capacity(self,p):
        return 7+(p+self.phase)%2

    def rotations(self,i):
        active=super().rotations(i)
        if self.cfg.get("stagger"):
            for p in active:
                if p<self.rs:
                    active[p]=(10,self.capacity(p))
        return active

    def rates(self,t):
        data,shadow,cfg=self.data,self.shadow,self.cfg
        mode=cfg.get("budget")
        vol=vol_budget(data.index_vol[t],cfg.get("vol",.13))
        e=1.
        if mode=="index_vol":
            e=vol
        elif mode=="downside":
            e=vol_budget(data.downside[t],.13/np.sqrt(2))
        elif mode=="shadow":
            e=vol_budget(shadow["vol"][t])
        elif mode=="water":
            peak=max(self.history[-cfg["window"]:])
            depth=1-self.history[-1]/peak
            e=1-.55*np.clip((depth-.05)/.10,0.,1.)
        elif mode=="core":
            e=.5+.5*vol
        elif mode in ("reentry","shadow_reentry"):
            increase=.10 if mode=="reentry" or shadow["rising"][t] else 0.
            e=min(vol,self.previous_e+increase)
        elif mode=="breadth":
            if data.breadth[t]>=.65 and shadow["corr"][t]>.70:
                e=.65
        elif mode=="stress":
            industries=data.sectors[t]
            industry_weight=np.bincount(industries,weights=self.weights).max()
            beta=np.where(np.isfinite(data.beta[t]),data.beta[t],1.)
            port_beta=self.weights @ beta if self.held.size else 1.
            e=min(1.,.08/max(1e-8,.10*(max(0.,port_beta)+industry_weight)))
        elif mode=="illiquid":
            valid=self.m.active_close[t] & (self.m.cl[t]>self.m.down[t]+1e-6)
            e=max(.50,1.-3*self.weights[~valid].sum())
        elif mode=="residual":
            e=.75 if data.index20[t]<-.05 else 1.
            if shadow["ret"][t]-shadow["beta"][t]*data.index20[t]<-.03:
                e*=.8
        alloc=cfg.get("allocation")
        if alloc=="regime":
            high=data.dispersion[t]>data.disp_median[t]
            low=data.dispersion[t]<=data.disp_median[t]
            alloc=("h5_first" if low and data.index_vol[t]>.2 and data.breadth[t]>.5 else
                   "inverse" if high else None)
        h=.30
        short=shadow["short"][t]
        if alloc=="h5_first":
            h=0.
        elif alloc=="ridge_first":
            h=1.
        elif alloc in ("inverse","tilt") and np.isfinite(short).all() and (short>0).all():
            score=1/short
            if alloc=="tilt":
                score=score*np.array([.70,.30])*shadow["long"][t]
            if np.isfinite(score).all() and score.sum()>0:
                h=score[1]/score.sum()
        return e,leg_rates(e,h)

    def limit(self,nav):
        return math.floor(round(nav*100)*self.e+1e-8)

    def step(self,i):
        px=np.nan_to_num(self.m.cl[i-1])
        self.value=(self.pos+self.pending).sum(axis=0)*px
        self.held=np.flatnonzero(self.value>0)
        self.weights=self.value/max(1.,self.value.sum())
        self.e,self.leg_part=self.rates(i-1)
        self.previous_e=self.e
        self.count_before=self.count_after=0
        flows_at=len(self.log["flows"])
        super().step(i)
        daily=self.log["daily"][-1]
        self.history.append(daily[2])
        self.control.append((i,str(rt.engine.parent.DAYS[i-1].date()),self.e,*self.leg_part,
                             self.count_before,self.count_after,self.value.sum()/self.history[-2]))
        if self.cfg.get("sector_flow"):
            day=defaultdict(float)
            for _,_,j,_,qty,price,_ in self.log["flows"][flows_at:]:
                if qty>0:
                    day[self.data.sectors[i-1,j]]+=qty*price
            self.recent_flow[i]=dict(day)

    def veto(self,t,j):
        return self.data.vol[t,j]>.40 or self.data.ret5[t,j]<-.10

    def alter(self,p,h,k,names,group,equity):
        t=self.i-1
        mode=self.cfg.get("pick")
        by_rank=sorted(names,key=lambda x:x[1])
        order=group.ridge if h==10 else group.alpha
        ranks=group.r if h==10 else group.q
        chosen={j for j,_ in names}
        alt=lambda: (j for j in order if j not in chosen and (h==10 or group.liq.get(j,False)))
        if mode in ("veto","replace","placebo"):
            allowed=[n for n in names if not self.veto(t,n[0])]
            if mode=="replace":
                for j in alt():
                    if len(allowed)>=len(names):
                        break
                    if not self.veto(t,j):
                        allowed.append((j,ranks[j]))
            if mode=="placebo":
                def key(n):
                    return hashlib.sha256(f"{self.date}|{p}|{self.m.symbols[n[0]]}".encode()).digest()
                allowed=sorted(names,key=key)[:len(allowed)]
            names=allowed
        elif mode=="two_sector":
            used=defaultdict(int)
            names=[]
            for j,r in by_rank:
                s=self.data.sectors[t,j]
                if used[s]<2:
                    names.append((j,r))
                    used[s]+=1
        elif mode=="opportunity":
            bins=rank_bucket([r for _,r in names],len(group.r))
            names=[n for n,b in zip(names,bins) if not self.data.opportunity[h][self.i,b]<=0]
        elif mode=="event":
            names=[n for n in names if n[0] not in self.data.events[self.i]]
        elif mode=="renewal":
            names=[n for n in names if not (self.pos[p,n[0]] and self.renewal[p,n[0]]>=2 and n[1]>k)]
            previous=[key for key in self.renewal if key[0]==p]
            old={key:self.renewal.pop(key) for key in previous}
            for j,_ in names:
                self.renewal[p,j]=1+(old.get((p,j),0) if self.pos[p,j] else 0)
        elif mode=="cluster" and self.held.size:
            sample=self.data.returns[t-59:t+1]
            names=[]
            for j,r in by_rank:
                cs=pairwise_correlations(sample,j,self.held)
                value=self.value[self.held[(cs>=.7)|(self.held==j)]].sum()
                if self.pos[p,j] or value+equity/k<=.08*self.history[-1]:
                    names.append((j,r))
        elif mode=="diversify" and names and self.held.size:
            from itertools import islice
            last=by_rank[-1][0]
            near=[last]+list(islice((j for j in alt() if ranks[j]>ranks[last]),3))
            sample=self.data.returns[t-59:t+1]
            held=sample[:,self.held]
            weight=self.weights[self.held]
            count=np.isfinite(held) @ weight
            port=np.divide(np.nan_to_num(held) @ weight,count,out=np.full(len(held),np.nan),where=count>0)
            available=[(correlation(sample[:,j],port),ranks[j],j) for j in near]
            winner=min((row for row in available if np.isfinite(row[0])),default=(0,0,last))[2]
            names=by_rank[:-1]+[(winner,ranks[winner])]
        if self.cfg.get("seats"):
            leg=int(h==5)
            fractional=self.carry[leg]+k*self.leg_part[leg]
            n=math.floor(fractional+1e-9)
            self.carry[leg]=fractional-n
            names=sorted(names,key=lambda x:x[1])
            n=min(len(names),n)
            names=dispersed(names,n) if self.cfg["seats"]=="spread" else names[:n]
        return names

    def choose(self,active,g,close,equity):
        first=len(self.log["selections"])
        original=super().choose(active,g,close,equity)
        logs={ (row[1],row[2]):row for row in self.log["selections"][first:] }
        del self.log["selections"][first:]
        result={}
        for p,(h,k,raw) in original.items():
            names=self.alter(p,h,k,raw,g,equity[p])
            self.count_before+=len(raw)
            self.count_after+=len(names)
            final={j for j,_ in names}
            for j,r in raw:
                if j not in final:
                    self.choices_audit.append((self.i,p,j,r,"removed"))
            for j,r in names:
                row=logs.get((p,j))
                if row is None:
                    self.choices_audit.append((self.i,p,j,r,"replacement"))
                    row=(self.i,p,j,r,h,bool(self.pos[p,j]),True,False,False)
                self.log["selections"].append(row)
            result[p]=(h,k,names)
        return result

    def two_step(self,choices,obligations):
        if not any(x in self.cfg for x in ("stock_cap","industry_cap","sector_flow")):
            return super().two_step(choices,obligations)
        fc=rt.engine.fc
        original=fc._freeze_close_buys
        def constrain(mode,cash,claims,hold,pending,rot,opens,closes,up,star,codes,date,rate,multiple):
            frozen=original(mode,cash,claims,hold,pending,rot,opens,closes,up,star,codes,date,rate,multiple)
            marks=self.m.cl[self.i]
            stock=marked_stock(marks,hold,pending)
            nav=(self.cash.sum()+self.claims.sum()+self.idle().sum()+
                 (sum(cash)-sum(rt.engine.native.cents(self.cash)))/100+stock)
            sector=self.data.sectors[self.i-1]
            by_symbol="stock_cap" in self.cfg
            group=lambda j:j if by_symbol else int(sector[j])
            used=defaultdict(float)
            if self.cfg.get("sector_flow"):
                for day in range(self.i-4,self.i):
                    for g,v in self.recent_flow.get(day,{}).items():
                        used[g]+=v
                fraction=.06
            else:
                fraction=self.cfg.get("stock_cap",self.cfg.get("industry_cap"))
                for balance in (hold,pending):
                    for (_,j),qty in balance.items():
                        used[group(j)]+=qty*marks[j]
            broker=fc._v1()
            orders=[]
            reserves=np.zeros(len(cash),dtype=np.int64)
            for order in frozen.orders:
                j=order.security
                g=group(j)
                before=used[g]
                q=order.external_by_sleeve
                qty=broker._legal_buy_shares(min(sum(q),max(0,math.floor((nav*fraction-before)*100/order.buy_limit_cents))),star[j])
                if qty:
                    allocation=tuple(broker._allocate(qty,q))
                    cost=np.asarray(broker._buy_order_reserve(allocation,order.buy_limit_cents,date,rate))
                    if np.all(reserves+cost<=cash):
                        reserves+=cost
                        used[g]+=qty*order.buy_limit_cents/100
                        orders.append(replace(order,external_by_sleeve=allocation))
                    else:
                        qty=0
                self.concentration.append((self.i,j,g,nav*fraction,before,sum(q),qty,used[g]))
                assert qty==0 or used[g]<=nav*fraction+1e-6
            return replace(frozen,orders=tuple(orders),reserved_cents=tuple(map(int,reserves)))
        with rt.engine.override(fc,"_freeze_close_buys",constrain):
            return super().two_step(choices,obligations)

    def supplement(self,frames):
        frames["control"]=pd.DataFrame(self.control,columns="i signal_date target_eq ridge_part h5_part before_seats after_seats prev_stock_fraction".split())
        frames["decisions"]=pd.DataFrame(self.choices_audit,columns="i p j rank change".split())
        if self.concentration:
            frames["concentration"]=pd.DataFrame(self.concentration,columns="i j group limit_cny prior_cny demand_shares permitted_shares protected_total_cny".split())

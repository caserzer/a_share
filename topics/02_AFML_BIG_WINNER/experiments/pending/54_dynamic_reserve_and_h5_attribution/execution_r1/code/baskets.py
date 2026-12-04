from collections import defaultdict
from functools import lru_cache
from env54 import *
from contract54 import equity_target
from gates54 import Rotation, downside_states, material_tightenings, align_events, signal_gate

def signals():
    b=benchmark().sort_index()
    ret=b.pct_change(fill_method=None)
    prior=b.pct_change(20,fill_method=None)
    out=[]
    for i in range(A-17,B):
        date=DAYS[i-1]
        loc=b.index.get_loc(date)
        tail=ret.iloc[max(0,loc-30):loc+1].tolist()
        out.append(dict(i=i,date=DAYS[i],prior20=prior.at[date],**{n:equity_target(tail,n) for n in ("sym20","lag10","semi20")}))
    return pd.DataFrame(out).set_index("i")

class Baskets:
    def __init__(self):
        self.m=rt.engine.native.load_market()
        self.raw=pd.read_parquet(rt.engine.PRIVATE/"close.parquet").reindex(index=DAYS,columns=self.m.symbols).to_numpy()
        self.actions={(day,j):(rec,div,ratio,listing) for day,ls in self.m.actions.items() for j,rec,div,pay,ratio,listing in ls}

    @lru_cache(maxsize=180000)
    def individual(self,i,j,h):
        m=self.m
        price=self.raw[i,j]
        if not np.isfinite(price) or price<=0: return None,"missing_entry_quote"
        held,claim,pending=1/price,0.,defaultdict(float)
        record={}
        path=[1.]
        for d in range(i,i+h+1):
            if d>i:
                if d in m.conversions and m.conversions[d][0]==j:
                    _,j,ratio=m.conversions[d]
                    held*=ratio
                if j not in m.sourced or (d,j) in m.unresolved or (d,j) in m.rights or (m.factor_jump[d,j] and (d,j) not in m.covered):
                    return None,"corporate_action_gap"
                if (d,j) in self.actions:
                    rec,div,ratio,listing=self.actions[d,j]
                    qty=record.get((rec,j),0.)
                    claim+=qty*div
                    pending[listing]+=qty*ratio
                held+=pending.pop(d,0.)
                mark=m.cl[d,j]
                if not np.isfinite(mark) or mark<=0: return None,"missing_holding_mark"
                path.append((held+sum(pending.values()))*mark+claim)
            if j in m.records[d]: record[d,j]=held
        return np.array(path),"complete"

    def evaluate(self,i,names,expected,h,limit):
        if i+h>limit: return np.nan,np.nan,"outside_segment"
        if len(names)!=expected: return np.nan,np.nan,"insufficient_seats"
        values=[]
        for j in names:
            path,reason=self.individual(i,j,h)
            if path is None: return np.nan,np.nan,reason
            values.append(path)
        path=np.mean(values,axis=0)
        return path[-1]-1,(1-path/np.maximum.accumulate(path)).max(),"complete"

def joint_boot(start,end):
    rng=np.random.default_rng(5401)
    n=end-start+1; w=np.zeros((10000,n),dtype=np.uint8)
    # Noncircular 20-session blocks; the same sampled dates apply to every phase, leg and signal.
    for a in range(0,10000,250):
        ix=(rng.integers(0,n-19,(250,(n+19)//20,1))+np.arange(20)).reshape(250,-1)[:,:n]
        np.add.at(w,(np.arange(a,a+250)[:,None],ix),1)
    return w

def draws(w,start,table,col,median=False):
    valid=table.dropna(subset=[col]).sort_values(col)
    if not len(valid): return np.full(len(w),np.nan)
    weights=w[:,valid.i.to_numpy(int)-start]
    v=valid[col].to_numpy(float)
    counts=weights.sum(axis=1)
    if median:
        cs=weights.cumsum(axis=1)
        lo=(cs >= ((counts+1)//2)[:,None]).argmax(axis=1)
        hi=(cs >= (counts//2+1)[:,None]).argmax(axis=1)
        out=(v[lo]+v[hi])/2
    else:
        out=np.divide(weights@v,counts,out=np.full(len(w),np.nan),where=counts>0)
    out[counts==0]=np.nan
    return out

def interval(v):
    finite=v[np.isfinite(v)]
    return (*np.quantile(finite,[.025,.975]),len(finite)) if len(finite) else (np.nan,np.nan,0)

def main():
    sig=signals(); csv("D3_targets",sig.reset_index())
    basket=Baskets()
    m=basket.m
    u=pd.read_parquet(ROOT/CFG["sources"]["joint_universe"])
    pool={i:m.symbols.get_indexer(g.sort_values("q").instrument).tolist() for i,g in u[u.ami_ok].groupby("entry_idx")}
    b=benchmark(); idx=b.reindex(DAYS)
    allrows=[]; d2=[]; events=[]; states=[]; gates={}; summaries=[]; rate_intervals=[]; differences=[]; d2_stats=[]
    for ph in (0,1):
        sel=read("C00",ph,"selections")
        names={(i,p):g.j.to_list() for (i,p),g in sel.groupby(["i","p"])}
        spend={}
        for arm in ("P_LEG","P_SLEEVE"):
            fl=read(arm,ph,"flows"); fl=fl[(fl.p>=5)&(fl.shares>0)]
            spend[arm]=(fl.price*fl.shares).groupby(fl.i).sum()
        for i in range(A,B):
            segment=1 if i<=MID else 2; end=MID if segment==1 else B-1
            for leg,sl in active(i,5,ph).items():
                h,k=(5,6) if leg=="h5" else (10,15)
                js=names.get((i,sl+(5 if leg=="h5" else 0)),[])
                ret,depth,reason=basket.evaluate(i,js,k,h,end)
                index=idx.iat[i+h]/idx.iat[i]-1 if i+h<=end else np.nan
                base=dict(phase=ph,segment=segment,leg=leg,i=i,date=DAYS[i],p=sl,ret=ret,mdd=depth,benchmark=index,
                          coverage=reason,names=" ".join(m.symbols[js]),**sig.loc[i,["sym20","semi20","lag10","prior20"]].to_dict())
                allrows.append(base)
                if leg=="h5":
                    near=[j for j in pool.get(i,[]) if j not in js][:6]
                    nr,_,ns=basket.evaluate(i,near,6,5,end)
                    delta=cents(spend["P_SLEEVE"].get(i,0))-cents(spend["P_LEG"].get(i,0))
                    d2.append(base|dict(neighbors=" ".join(m.symbols[near]),neighbor_ret=nr,neighbor_coverage=ns,
                              group="positive" if delta>0 else "negative" if delta<0 else "zero",delta_buy_cents=delta,
                              ret_gap=ret-nr))
    rotations=pd.DataFrame(allrows); matches=pd.DataFrame(d2)
    parquet("D2_baskets",matches);parquet("D3_rotations",rotations)
    for seg,(start,end) in enumerate(((A,MID),(MID+1,B-1)),1):
        w=joint_boot(start,end)
        phase_gap={}
        for (ph,leg),g in rotations[rotations.segment==seg].groupby(["phase","leg"]):
            valid=g[g.coverage=="complete"]; schedule=g.i.to_list()
            complete=set(valid.i); tall=valid.set_index("i")
            h=5 if leg=="h5" else 10
            gate=dict(inputs_complete=True)
            base=dict(phase=ph,segment=seg,leg=leg)
            for n in ("sym20","lag10","semi20"):
                s=sig[n]
                series={"enter":s.index[(s<1)&(s.shift()==1)],"release":s.index[(s==1)&(s.shift()<1)],
                        "material":[s.index[0]+i for i in material_tightenings(s)]}
                sets={"all":valid}
                for kind,ev in series.items():
                    aud=align_events(ev,schedule,complete,segment=(start,end),horizon=h)
                    for origin,i,status in aud: events.append(base|dict(signal=n,kind=kind,origin=origin,i=i,status=status))
                    dates=[i for origin,i,status in aud if status=="eligible"]
                    cohort=tall.loc[dates].reset_index();sets[kind]=cohort
                    if n in ("sym20","lag10") and kind=="material":
                        tag=n[:3]
                        gate[tag+"_material_events"]=len(cohort); gate[tag+"_material_median_mdd"]=cohort.mdd.median()
                        phase_gap[ph,leg,tag]=draws(w,start,cohort,"mdd",True)
                    if n=="sym20" and kind=="enter":
                        gate.update(sym_events=len(cohort),sym_mean_return=cohort.ret.mean())
                for kind,cohort in sets.items():
                    if kind=="all" and n!="sym20": continue
                    row=base|dict(signal=n,kind=kind,n=len(cohort),positive=(cohort.ret>0).sum(),negative=(cohort.ret<0).sum(),
                        mean_gain=cohort.loc[cohort.ret>0,"ret"].mean(),mean_loss=cohort.loc[cohort.ret<0,"ret"].mean(),
                        median_mdd=cohort.mdd.median(),mean_ret=cohort.ret.mean(),mean_benchmark=cohort.benchmark.mean())
                    for c,med in (("mdd",True),("ret",False)):
                        row[c+"_low"],row[c+"_high"],row[c+"_usable_draws"]=interval(draws(w,start,cohort,c,med))
                    summaries.append(row)
            selected=[Rotation(r.i,r.prior20,r.sym20,r.semi20,r.ret) for r in valid.itertuples()]
            gate["rotations"]=selected;gates[ph,seg,leg]=gate
            for regime,counts in downside_states(selected).items():
                states.append(base|dict(regime=regime)|counts)
                z=valid[(valid.sym20.lt(1)|valid.semi20.lt(1))&(np.sign(valid.prior20)=={"up":1,"down":-1,"flat":0}[regime])].copy()
                z["share_gap"]=(z.semi20<1).astype(int)-(z.sym20<1).astype(int)
                lo,hi,used=interval(draws(w,start,z,"share_gap"))
                rate_intervals.append(base|dict(regime=regime,share_gap=z.share_gap.mean(),lo=lo,hi=hi,draws=used))
        for ph in (0,1):
            gap=sum(weight*(phase_gap[ph,leg,"sym"]-phase_gap[ph,leg,"lag"]) for leg,weight in CFG["gate_policy"]["leg_weights"].items())
            val=sum(weight*(gates[ph,seg,leg]["sym_material_median_mdd"]-gates[ph,seg,leg]["lag_material_median_mdd"]) for leg,weight in CFG["gate_policy"]["leg_weights"].items())
            lo,hi,used=interval(gap);differences.append(dict(phase=ph,segment=seg,weighted_mdd_gap=val,lo=lo,hi=hi,draws=used))
        for (ph,label),g in matches[matches.segment==seg].groupby(["phase","group"]):
            z=g.dropna(subset=["ret_gap"])
            lo,hi,used=interval(draws(w,start,z,"ret_gap"))
            d2_stats.append(dict(phase=ph,segment=seg,group=label,scheduled=len(g),complete=len(z),selected=z.ret.mean(),
                                 neighbor=z.neighbor_ret.mean(),gap=z.ret_gap.mean(),benchmark=z.benchmark.mean(),lo=lo,hi=hi,draws=used))
    csv("D2_groups",d2_stats);parquet("D3_event_mapping",events);csv("D3_event_summary",summaries);csv("D3_state",states)
    csv("D3_state_intervals",rate_intervals);csv("D3_timing",differences)
    jsonout(OUT/"D3_gates.json",{k:signal_gate(k,gates,CFG["gate_policy"]) for k in ("timing","downside","asymmetric")})

if __name__=="__main__": main()

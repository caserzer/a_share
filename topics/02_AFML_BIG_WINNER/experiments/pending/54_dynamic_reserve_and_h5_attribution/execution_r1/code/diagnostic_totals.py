"""Evaluate the full-window H5 comparison including rotations crossing February 2025; summarize actual donors."""
from collections import Counter
from env54 import *
from baskets import Baskets,joint_boot,draws,interval
def main():
    f=pd.read_parquet(OUT/"diagnostics/D2_baskets.parquet");b=Baskets();idx=benchmark().reindex(DAYS)
    m=b.m
    dupe=Counter((i,j) for i,rows in m.actions.items() for j,*_ in rows)
    rotations=pd.read_parquet(OUT/"diagnostics/D3_rotations.parquet")
    affected=f.coverage.eq("outside_segment")|f.neighbor_coverage.eq("outside_segment")
    audit=[]
    for (i,j),count in dupe.items():
        if count<=1 or not A<=i<=B:continue
        items=[v for v in m.actions[i] if v[0]==j]
        record={v[1] for v in items};listings={v[5] for v in items if v[4]}
        assert len(record)==1 and len(listings)<=1
        b.actions[i,j]=(record.pop(),sum(v[2] for v in items),sum(v[4] for v in items),next(iter(listings),i))
        symbol=m.symbols[j]
        primary=(rotations.i<i)&(rotations.i+rotations.leg.map({"h5":5,"ridge":10})>=i)&rotations.names.str.contains(symbol)
        near=(f.i<i)&(f.i+5>=i)&f.neighbors.str.contains(symbol)
        assert not primary.any()
        affected|=near
        audit.append(dict(date=DAYS[i],instrument=symbol,action_rows=count,affected_D3_selected=int(primary.sum()),affected_D2_neighbors=int(near.sum())))
    csv("D2_multi_distribution_check",audit)
    for k,row in f[affected].iterrows():
        for field,names_col,ret_col,status_col in [("original","names","ret","coverage"),("neighbor","neighbors","neighbor_ret","neighbor_coverage")]:
            js=m.symbols.get_indexer(row[names_col].split()).tolist();assert min(js,default=0)>=0
            value,md,reason=b.evaluate(row.i,js,6,5,B-1)
            f.loc[k,[ret_col,status_col]]=[value,reason]
            if field=="original":f.at[k,"mdd"]=md
        if row.i+5<B:f.at[k,"benchmark"]=idx.iloc[row.i+5]/idx.iloc[row.i]-1
    f["ret_gap"]=f.ret-f.neighbor_ret
    w=joint_boot(A,B-1);rows=[]
    for (ph,grp),g in f.groupby(["phase","group"]):
        valid=g[g.coverage.eq("complete")&g.neighbor_coverage.eq("complete")]
        lo,hi,count=interval(draws(w,A,valid,"ret_gap"))
        rows.append(dict(phase=ph,group=grp,scheduled=len(g),complete=len(valid),selected=valid.ret.mean(),neighbor=valid.neighbor_ret.mean(),
                         gap=valid.ret_gap.mean(),index_return=valid.benchmark.mean(),lo=lo,hi=hi,effective_draws=count))
    parquet("D2_full_baskets",f);csv("D2_full_groups",rows)
    segrows=[]
    for seg,(first,last) in enumerate(((A,MID),(MID+1,B-1)),1):
        w=joint_boot(first,last)
        for (ph,grp),g in f[f.segment==seg].groupby(["phase","group"]):
            valid=g[g.coverage.eq("complete")&g.neighbor_coverage.eq("complete")&(g.i+5<=last)]
            lo,hi,count=interval(draws(w,first,valid,"ret_gap"))
            segrows.append(dict(phase=ph,segment=seg,group=grp,scheduled=len(g),complete=len(valid),selected=valid.ret.mean(),
                                neighbor=valid.neighbor_ret.mean(),gap=valid.ret_gap.mean(),benchmark=valid.benchmark.mean(),lo=lo,hi=hi,draws=count))
    csv("D2_segment_groups",segrows)
    csv("D2_coverage",f.groupby(["phase","coverage","neighbor_coverage"]).size().rename("rotations").reset_index())
    r=pd.read_parquet(OUT/"diagnostics/D5_rotations.parquet")
    r["size"]=np.select([r.prior_per_seat>r.leg_mean_per_seat,r.prior_per_seat<r.leg_mean_per_seat],["above","below"],default="at_mean")
    g=r.groupby(["arm","phase","leg","size"])
    out=g.agg(rotations=("i","size"),deposit_cents=("reserve_in","sum"),refund_cents=("reserve_out","sum"),paid_rotations=("reserve_in",lambda v:v.gt(0).sum()),
              available_cents=("opening_available","sum"),donor_capacity_cents=("donor_capacity","sum"),internal_fundable_cents=("intra_fundable","sum"),
              own_rotation_pnl_cny=("own_pnl_cny","sum")).reset_index()
    csv("D5_donor_sizes",out)
    print("D2 full",pd.DataFrame(rows).groupby("phase").complete.sum().to_dict())
if __name__=="__main__":main()

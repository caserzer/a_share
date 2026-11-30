"""Audit every stored prompt/response and rerun chosen dates directly via HF generate."""
import argparse
import hashlib
from collections import Counter
import json

import pandas as pd

from author_inputs import HOME,MODEL_REV,parse


def audit():
    prompts=pd.read_parquet(HOME/"prompts.parquet").set_index("signal_date",verify_integrity=True)
    prof=json.loads((HOME/"profiles.json").read_text())
    records=[json.loads(p.read_text()) for p in sorted((HOME/"responses/compact").glob("*.json"))]
    masks=pd.read_parquet(HOME/"author_masks.parquet").set_index("signal_date",verify_integrity=True)
    receipt=[]
    for r in records:
        dt=pd.Timestamp(r["signal_date"]); q=str(dt.to_period("Q"))
        if dt not in masks.index: continue
        p=prompts.loc[dt]
        assert r["model_revision"]==MODEL_REV and not r["probe"]
        assert hashlib.sha256(p.compact.encode()).hexdigest()==r["prompt_sha256"]
        assert p.state in p.compact and r["execution"]==str(p.execution.date()) and dt<p.execution
        assert pd.Timestamp(prof[q]["train_max_maturity"])<dt.to_period("Q").start_time
        selected=parse(r["raw_response"],prof[q]["candidates"],"compact") if r["decode_complete"] else None
        m=masks.loc[dt]
        assert bool(m.format_fallback)==(selected is None)
        expected=prof[q]["candidates"][:10] if selected is None else selected
        assert list(m.selected)==expected and len(m.selected)==len(m.static)==len(m.random)
        assert m.active_n==len(m.selected) and len(m.random)==len(set(m.random))
        key=" ".join(sorted(m.selected))
        receipt.append(dict(date=dt,execution=p.execution,quarter=q,selection=key,ordered_selection=" ".join(m.selected),
                            active_n=int(m.active_n),fallback=bool(m.format_fallback),empty=bool(m["empty"]),
                            static_overlap=len(set(m.selected)&set(m.static)),equals_static=set(m.selected)==set(m.static)))
    allr=pd.DataFrame(receipt).set_index("date")
    if len(allr)!=len(masks):raise ValueError("mask row mismatch")
    group=[]
    for q,g in allr.groupby("quarter"):
        counts=g.selection.value_counts(dropna=False)
        changes=g.selection.ne(g.selection.shift()).iloc[1:]
        group.append(dict(quarter=q,days=len(g),unique_masks=int(len(counts)),unique_ordered_outputs=g.ordered_selection.nunique(),modal_share=counts.iloc[0]/len(g),
                          modal_mask=counts.index[0],changes_inside_quarter=int(changes.sum()),same_as_static_days=int(g.equals_static.sum()),
                          avg_overlap_with_static=g.static_overlap.mean(),n_min=g.active_n.min(),n_median=g.active_n.median(),
                          n_max=g.active_n.max(),n_mean=g.active_n.mean(),fallback=g.fallback.sum(),empty=g["empty"].sum()))
    qtab=pd.DataFrame(group);qtab.to_csv(HOME/"activation_by_quarter.csv",index=False)
    yearly=[]
    for year,g in allr.groupby(allr.index.year):
        label="before_GRPO" if year<2024 else "reported_GRPO_year" if year==2024 else "paper_evaluation_year" if year==2025 else "after_paper_evaluation"
        sets=[set(v.split()) for v in g.selection]
        overlaps=[len(a&b)/len(a|b) if a|b else 1. for a,b in zip(sets,sets[1:])]
        yearly.append(dict(signal_year=year,model_history=label,days=len(g),active_mean=g.active_n.mean(),
                           active_median=g.active_n.median(),natural_10=(g.active_n.eq(10)&~g.fallback).sum(),
                           distinct_masks=g.selection.nunique(),adjacent_jaccard=pd.Series(overlaps).mean(),
                           earlier_than_published_weight_revision=g.index.to_series().lt("2026-09-08").sum()))
    pd.DataFrame(yearly).to_csv(HOME/"activation_by_signal_year.csv",index=False)
    factor_uses=Counter(name for selected in masks.selected for name in selected)
    available=Counter(name for day in masks.index for name in prof[str(day.to_period("Q"))]["candidates"])
    pd.DataFrame([dict(factor=n,selected_days=factor_uses[n],candidate_days=k,activation_if_candidate=factor_uses[n]/k)
                  for n,k in sorted(available.items())]).sort_values(["selected_days","factor"],ascending=[False,True]).to_csv(
                  HOME/"activation_by_factor.csv",index=False)
    ex=allr.execution.dt.year.eq(2025)
    annual_2025=int(prompts.execution.dt.year.eq(2025).sum())
    paper_table=[]
    for arm in ["selected","static","random"]:
        days=allr.loc[ex].index.sort_values()
        g=masks.reindex(days)
        active=list(map(set,g[arm]))
        jaccard=[len(a&b)/len(a|b) if a|b else 1. for a,b in zip(active,active[1:])]
        counts=list(map(len,active))
        paper_table.append(dict(arm=arm,window="2025 execution days",days=len(g),n_median=pd.Series(counts).median(),
                                n_mean=pd.Series(counts).mean(),adjacent_jaccard=pd.Series(jaccard).mean(),
                                changed_adjacent_sets=sum(x<1 for x in jaccard)))
    paper_table.append(dict(arm="paper CSI300 Table 27",window="paper 2025 decision days",days=243,
                            n_median=9,n_mean=9.00,adjacent_jaccard=.5940,changed_adjacent_sets=None))
    pd.DataFrame(paper_table).to_csv(HOME/"paper_selection_dynamics_2025.csv",index=False)
    summary=dict(completed_rows=len(allr),expected_rows=len(prompts),weight_revision=MODEL_REV,prompt_hashes_verified=len(allr),
                 scored_execution_days_2025=int(ex.sum()),expected_execution_days_2025=annual_2025,
                 first=str(allr.index.min().date()),last=str(allr.index.max().date()),format_fallbacks=int(allr.fallback.sum()),
                 empty=int(allr["empty"].sum()),within_quarter_mask_changes=int(qtab.changes_inside_quarter.sum()),
                 distinct_factor_lists=int(allr.selection.nunique()),active_count_histogram={str(k):int(v) for k,v in allr.active_n.value_counts().sort_index().items()},
                 prompt_version="numeric_price_index_observed_members_v2",generated_thinking=False,GRPO_retrained=False,
                 epistemic_status="retrospective checkpoint inference",forward_count=0)
    (HOME/"coverage.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))


def activation_support():
    masks=pd.read_parquet(HOME/"author_masks.parquet",columns=["signal_date","selected"])
    flat=masks.explode("selected").dropna().rename(columns={"selected":"factor"})
    factors=sorted(flat.factor.unique())
    path=HOME.parents[2]/"features/alpha101/300.parquet"
    source=pd.read_parquet(path,columns=["signal_date",*factors],filters=[("signal_date",">=",masks.signal_date.min())])
    totals=source.groupby("signal_date").size()
    finite=source.groupby("signal_date")[factors].count()
    uniq=source.groupby("signal_date")[factors].nunique()
    rows=[]
    for row in flat.itertuples():
        date,name=row.signal_date,row.factor
        rows.append(dict(signal_date=date,factor=name,eligible_stocks=int(totals.at[date]),
                         observed=int(finite.at[date,name]),observed_distinct=int(uniq.at[date,name])))
    support=pd.DataFrame(rows)
    support.to_parquet(HOME/"active_factor_data_300.parquet",index=False,compression="zstd")
    agg=support.assign(no_observations=support.observed.eq(0),less_than_two=support.observed_distinct.lt(2)).groupby("factor").agg(
        active_days=("signal_date","size"),no_observations=("no_observations","sum"),less_than_two_distinct_observed=("less_than_two","sum"),
        observed_stock_days=("observed","sum"),eligible_stock_days=("eligible_stocks","sum")).reset_index()
    agg["observed_share"]=agg.observed_stock_days/agg.eligible_stock_days
    agg.sort_values("observed_share").to_csv(HOME/"activation_support_300.csv",index=False)


def count_outlier_targets():
    path=HOME/"independent_count_outlier.json"
    if not path.is_file():
        return
    records=[]
    data=json.loads(path.read_text())
    for comparison in data["dates"]:
        day=pd.Timestamp(comparison["date"])
        groups={"formal":comparison["main_selected"],"independent":comparison["direct_selected"]}
        for pool in ["300","800","800ex300"]:
            base=HOME.parents[1]/"alpha101/h5/contributions"/pool/(str(day.to_period("Q"))+".parquet")
            daily=pd.read_parquet(base,filters=[("signal_date","=",day)])
            assert len(daily) and daily.instrument.is_unique
            targets={}
            for key,mask in groups.items():
                scores=daily[mask].sum(axis=1)
                order=daily.assign(score=scores).sort_values(["score","instrument"],ascending=False)
                targets[key]=order.instrument.head(10).tolist()
            overlap=set(targets["formal"])&set(targets["independent"])
            records.append(dict(signal_date=str(day.date()),pool=pool,eligible=len(daily),formal_n=len(groups["formal"]),
                                independent_n=len(groups["independent"]),overlapping_top10=len(overlap),
                                formal_top10=" ".join(targets["formal"]),independent_top10=" ".join(targets["independent"])))
    pd.DataFrame(records).to_csv(HOME/"independent_count_target_check.csv",index=False)


def direct(args):
    import torch
    from author_infer import chat_ids,open_model
    args.threads=10;args.gpu_layers=4;args.stream=True;args.batch=1;args.mode="compact"
    if args.cpu_direct:
        from transformers import AutoModelForCausalLM,AutoTokenizer
        torch.set_num_threads(8)
        tok=AutoTokenizer.from_pretrained(args.model,local_files_only=True)
        model=AutoModelForCausalLM.from_pretrained(args.model,local_files_only=True,torch_dtype=torch.bfloat16,
                                                   low_cpu_mem_usage=True,attn_implementation="sdpa").eval()
        device="cpu"; rec=dict(model_revision=MODEL_REV,dtype="bfloat16",device="cpu",threads=8)
    else:
        model,tok,rec=open_model(args)
        device="cuda:0"
    prompts=pd.read_parquet(HOME/"prompts.parquet").set_index("signal_date",verify_integrity=True)
    profiles=json.loads((HOME/"profiles.json").read_text())
    details=[]
    with torch.inference_mode():
        for dt in args.dates:
            t=pd.Timestamp(dt)
            r=prompts.loc[t]; q=str(t.to_period("Q"))
            ids=chat_ids(tok,r,args.mode)
            x=torch.tensor([ids],device=device)
            result=model.generate(input_ids=x,attention_mask=torch.ones_like(x),do_sample=False,max_new_tokens=96,
                                  pad_token_id=tok.pad_token_id,use_cache=True)
            new=result[0,len(ids):].tolist()
            end=new[-1] in model.generation_config.eos_token_id
            raw=tok.decode(new,skip_special_tokens=True).strip()
            parsed=parse(raw,profiles[q]["candidates"],args.mode) if end else None
            base=json.loads((HOME/"responses/compact"/(str(t.date())+".json")).read_text())
            actual=parse(base["raw_response"],profiles[q]["candidates"],args.mode) if base["decode_complete"] else None
            details.append(dict(date=dt,inputs_sha256=hashlib.sha256(r.compact.encode()).hexdigest(),input_tokens=len(ids),
                                direct_tokens=new,direct_raw=raw,direct_selected=parsed,main_selected=actual,
                                main_raw=base["raw_response"],equal_mask=(parsed is None and actual is None) or (parsed is not None and actual is not None and set(parsed)==set(actual)),
                                equal_order=parsed==actual,identical_text=raw==base["raw_response"]))
    rec.update(comparison="Transformers.generate; fresh full prompt and KV cache per date; no shared prefix/batch",
               max_new_tokens=96,dates=details)
    (HOME/args.qa_file).write_text(json.dumps(rec,indent=2)+"\n")
    print([(x["date"],x["equal_mask"],x["identical_text"]) for x in details])


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["audit","direct"])
    p.add_argument("--dates",nargs="+",default=["2024-12-31","2025-01-03","2025-04-11"])
    p.add_argument("--model",default="/tmp/ep44_finstep_bf16")
    p.add_argument("--cpu-direct",action="store_true")
    p.add_argument("--qa-file",default="independent_decode.json")
    args=p.parse_args()
    if args.action=="audit":
        audit();count_outlier_targets();activation_support()
    else:direct(args)

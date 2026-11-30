"""Prepare point-in-time, resumable daily prompts and matched-count controls."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
EP = HERE.parent
OUT = EP/"outputs"
HOME = OUT/"signals/author/h5"
HOME.mkdir(parents=True,exist_ok=True)
STAT = OUT/"signals/alpha101/h5"
MODEL_REV = "82c2aa5fcdda6b4ff00caeba68b0903f13d0e1a5"
CODE_REV = "5a55d35c2efb9157b5d58f869d2c8c1afb511768"


def description(name, equation, historical_ic):
    features = []
    f = equation.lower()
    for token, semantic in [("correlation", "co-movement"), ("indneutralize", "within-industry"),
                            ("adv", "traded-value liquidity"), ("volume", "share volume"),
                            ("vwap", "daily volume-weighted price"), ("returns", "prior daily returns"),
                            ("delay", "lagged price/flow"), ("delta", "change"), ("ts_rank", "trailing relative level")]:
        if token in f:
            features.append(semantic)
    mechanism = ", ".join(features) or "price-level or intraday-range contrast"
    return f"{name} | {mechanism} | train mean RankIC {historical_ic:+.4f} | {equation}"


def prepare():
    from alpha_r1.inference.prompts import build_selection_prompt, SYSTEM_PROMPT
    formulas = json.loads((HERE/"formulae.json").read_text())
    models = json.loads((STAT/"models.json").read_text())
    folds = pd.read_csv(STAT/"training_folds.csv").set_index("quarter")
    ic = pd.read_parquet(STAT/"daily_training_factor_ic.parquet")
    masks = pd.read_parquet(STAT/"masks.parquet",columns=["signal_date","quarter"])
    states = pd.read_parquet(OUT/"features/r78/states.parquet")
    calendar = states.index
    semantics=(HERE/"descriptions.txt").read_text().splitlines()
    assert len(semantics)==101
    profiles = {}
    days = []
    for quarter, group in masks.groupby("quarter"):
        model = models[quarter]
        end = pd.Timestamp(folds.at[quarter,"last_signal"])
        last_maturity = pd.Timestamp(folds.at[quarter,"max_maturity"])
        assert last_maturity < pd.Period(quarter,freq="Q").start_time
        mean_ic = ic.loc[:end].mean()
        candidates = [model["columns"][j] for j in model["candidate"]]
        lines = [description(name,formulas[name],mean_ic[name]) for name in sorted(candidates)]
        block = "\n".join(lines)
        brief="\n".join(f"{n}: {semantics[int(n[5:])-1]} IC {mean_ic[n]:+.4f}" for n in sorted(candidates))
        profiles[quarter] = dict(candidates=candidates,description=block,compact_description=brief,train_max_maturity=str(last_maturity.date()))
        for t in group.signal_date:
            state = states.loc[t]
            new_day = calendar.searchsorted(t,side="right")
            execution = calendar[new_day] if new_day<len(calendar) else pd.NaT
            state_text = (f"At {t.date()} close, China CSI300 price index cumulative 20-session return {state.index_ret20:+.5f}, "
                          f"20-session daily return volatility {state.index_vol20:.5f}, fraction advancing among historical CSI300 members with observed returns "
                          f"{state.breadth:.5f}, same-member daily cross-sectional return standard deviation {state.dispersion:.5f}.")
            official = build_selection_prompt(str(execution.date()),block,market_state=state_text,
                                               asset_info="Historical CSI300 eligible A-shares; equal-weight top 10; five staggered capital sleeves.")
            # Front-load identical quarterly information for generation backends with prefix caching.
            compact = ("Select 0 to 10 of the following named factors for a China CSI300 five-trading-day strategy. "
                       "Factor descriptions below use only the formula and strictly mature training observations. "
                       "RankIC is rank correlation with the five-day forward return; a negative value is a reverse signal.\n"
                       + brief + "\n" + state_text + "\nThe next execution open is " + str(execution.date())
                       + ". Return only the chosen three-digit IDs separated by spaces, or NONE. "
                         "Choose the number you judge appropriate, up to ten. No explanations.")
            days.append(dict(signal_date=t, execution=execution, quarter=quarter,state=state_text,
                             official=official,compact=compact,system=SYSTEM_PROMPT))
    (HOME/"profiles.json").write_text(json.dumps(profiles,indent=2))
    pd.DataFrame(days).to_parquet(HOME/"prompts.parquet",index=False,compression="zstd")
    return days


def parse(text,candidates,mode):
    if mode=="official":
        tagged = re.search(r"<alpha_list>(.*?)</alpha_list>",text,re.I|re.S)
        if not tagged:
            return None
        text=tagged.group(1).strip()
        if not text:
            return []
        # Validate the registered local pool, including original formulas absent from the 82-code repository.
        ids = re.findall(r"alpha(\d{3})",text,re.I)
    else:
        result=text.split("</think>")[-1].strip().strip("`").strip()
        if result.upper() in {"NONE","[]","<ALPHA_LIST></ALPHA_LIST>"}:
            return []
        tag = re.fullmatch(r"<alpha_list>(.*?)</alpha_list>",result,flags=re.I|re.S)
        if tag:
            result=tag.group(1).strip()
        if result.startswith("[") and result.endswith("]"):
            result=result[1:-1].strip()
        pattern=r"(?:<?(?:alpha[#_ -]?)?\d{3}>?)(?:(?:[\s,，;；、|]+|(?<=>)(?=<))(?:<?(?:alpha[#_ -]?)?\d{3}>?))*[.]?"
        if not re.fullmatch(pattern, result, flags=re.I):
            return None
        ids=re.findall(r"\d{3}",result)
    selected=list(dict.fromkeys("alpha"+i for i in ids))
    if not selected or len(selected)>10 or any(n not in candidates for n in selected):
        return None
    return selected


def build_scores(mode="compact"):
    records_dir = HOME/"responses"/mode
    records = [json.loads(f.read_text()) for f in sorted(records_dir.glob("*.json"))]
    if not records:
        return
    profiles=json.loads((HOME/"profiles.json").read_text())
    models=json.loads((STAT/"models.json").read_text())
    meta=pd.read_parquet(STAT/"300.parquet",columns=["signal_date","entry_idx","instrument","h_label","maturity"])
    scores=[]; history=[]
    for r in records:
        t=pd.Timestamp(r["signal_date"])
        q=str(t.to_period("Q"))
        p=profiles[q]; cans=p["candidates"]
        selected=parse(r["raw_response"],cans,mode) if r["decode_complete"] else None
        fallback = selected is None
        selected = cans[:10] if fallback else selected
        n=len(selected)
        rng=np.random.default_rng(np.random.SeedSequence([4401,5,t.toordinal(),44]))
        random=rng.choice(cans,size=n,replace=False).tolist()
        fixed=cans[:n]
        history.append(dict(signal_date=t,selected=selected,static=fixed,random=random,active_n=n,
                            format_fallback=fallback,empty=n==0,decoder_returned_eos=r["decode_complete"],
                            parsed_n=0 if fallback else n,raw_response=r["raw_response"],
                            training_max_maturity=p["train_max_maturity"]))
        # This path works before and after the longer all-pool contribution archival run.
        keys=meta[meta.signal_date.eq(t)].copy()
        m=models[q]
        x=pd.read_parquet(OUT/"features/alpha101/300.parquet",filters=[("signal_date","=",t)],
                          columns=["signal_date","instrument"]+sorted(set(selected+fixed+random)))
        g=keys.merge(x,on=["signal_date","instrument"],how="left",validate="1:1")
        assert len(g)==len(keys)
        for col,active in [("author",selected),("author_static_n",fixed),("author_random_n",random)]:
            value=np.full(len(g),m["candidate_intercept"])
            for name in active:
                j=m["columns"].index(name)
                value+=(g[name].astype("float64").fillna(m["median"][j]).to_numpy()-m["mean"][j])/m["sd"][j]*m["candidate_coef"][j]
            keys[col]=value
        keys["active_n"]=n
        scores.append(keys)
    dest=HOME if mode=="compact" else HOME/"official_smoke"
    dest.mkdir(parents=True,exist_ok=True)
    for name,frame in [("300",pd.concat(scores)),("author_masks",pd.DataFrame(history))]:
        tmp=dest/(name+".partial")
        frame.to_parquet(tmp,index=False,compression="zstd");tmp.replace(dest/(name+".parquet"))


if __name__=="__main__":
    import argparse,sys
    p=argparse.ArgumentParser()
    p.add_argument("which",choices=["prepare","score"])
    p.add_argument("--source",type=Path,default=Path("/tmp/ep44_finstep_src"))
    p.add_argument("--mode",choices=["compact","official"],default="compact")
    args=p.parse_args()
    sys.path.insert(0,str(args.source/"src"))
    if args.which=="prepare":
        rows=prepare();print("prompts",len(rows))
    else:
        build_scores(args.mode)

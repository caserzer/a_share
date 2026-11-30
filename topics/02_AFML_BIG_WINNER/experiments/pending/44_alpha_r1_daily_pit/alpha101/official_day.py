"""Use the author's reasoning prompt, BF16 backend, and greedy output on one historical date."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

import pandas as pd
import torch
from transformers import StoppingCriteria,StoppingCriteriaList
from transformers.generation.streamers import BaseStreamer

from author_inputs import HOME,MODEL_REV,CODE_REV,parse


def save(path,doc):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc,indent=2,ensure_ascii=False))
    tmp.replace(path)


class Progress(BaseStreamer):
    def __init__(self,path,receipt):
        self.path=path
        self.receipt=receipt
        self.first=True
        self.ids=[]
        self.start=time.perf_counter()

    def put(self,value):
        if self.first:
            self.first=False
            return
        self.ids.extend(value.reshape(-1).tolist())
        if len(self.ids)%32==0: self.record()

    def end(self):
        self.record()

    def record(self):
        save(self.path,dict(self.receipt,generated_tokens=len(self.ids),elapsed_seconds=time.perf_counter()-self.start,
                            complete=False))


class StopFile(StoppingCriteria):
    def __init__(self,path):
        self.path=path

    def __call__(self,input_ids,scores,**kwargs):
        return self.path.exists()


def main(args):
    sys.path.insert(0,str(args.source/"src"))
    from alpha_r1.inference.model import HFBackend
    from alpha_r1.parsing.output_parser import parse_alpha_list
    torch.set_num_threads(args.threads)
    model=HFBackend(args.model,device_map="cpu",torch_dtype="bfloat16",temperature=0,top_p=.7,max_tokens=12288)
    t=pd.Timestamp(args.date)
    prompts=pd.read_parquet(HOME/"prompts.parquet").set_index("signal_date")
    r=prompts.loc[t]
    candidates=json.loads((HOME/"profiles.json").read_text())[str(t.to_period("Q"))]["candidates"]
    tokens=model.tokenizer.apply_chat_template([{"role":"system","content":r.system},{"role":"user","content":r.official}],
                                               tokenize=False,add_generation_prompt=True)
    inp=model.tokenizer(tokens,return_tensors="pt")
    out=args.output if args.output else HOME/"official_day"
    out.mkdir(parents=True,exist_ok=True)
    if (out/(args.date+".json")).exists():
        raise FileExistsError(f"Existing single-day diagnostic. Choose a fresh --output directory: {out}")
    receipt=dict(signal_date=args.date,model_revision=MODEL_REV,source_revision=CODE_REV,device="cpu",dtype="bfloat16",
                 max_new_tokens=12288,threads=args.threads,greedy=True,official_default_thinking=True,
                 input_tokens=int(inp.input_ids.shape[1]),prompt_sha256=hashlib.sha256(r.official.encode()).hexdigest())
    progress=Progress(out/"progress.json",receipt)
    progress.record()
    with torch.inference_mode():
        result=model.model.generate(**inp,**model._gen_kwargs(),streamer=progress,
                                    stopping_criteria=StoppingCriteriaList([StopFile(out/"stop.request")]))
    generated=result[0,inp.input_ids.shape[1]:].tolist()
    finished=generated[-1] in model.model.generation_config.eos_token_id
    raw=model.tokenizer.decode(generated,skip_special_tokens=True).strip()
    commit=dict(receipt,generated_tokens=len(generated),elapsed_seconds=time.perf_counter()-progress.start,
                complete=finished,raw_response=raw,
                stop_reason="EOS" if finished else "diagnostic_stopped_due_to_measured_memory_bandwidth_contention" if (out/"stop.request").exists() else "max_new_tokens",
                official_parser=parse_alpha_list(raw) if finished else None,
                registered_candidate_parser=parse(raw,candidates,"official") if finished else None)
    save(out/(args.date+".json"),commit)
    save(out/"progress.json",{k:v for k,v in commit.items() if k!="raw_response"})
    print(f"official prompt {args.date} generated {len(generated)} tokens, EOS={finished}, "
          f"selected {commit['registered_candidate_parser']}",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--date",default="2025-01-03")
    p.add_argument("--model",default="/tmp/ep44_finstep_bf16")
    p.add_argument("--source",type=Path,default=Path("/tmp/ep44_finstep_src"))
    p.add_argument("--threads",type=int,default=6)
    p.add_argument("--output",type=Path)
    main(p.parse_args())

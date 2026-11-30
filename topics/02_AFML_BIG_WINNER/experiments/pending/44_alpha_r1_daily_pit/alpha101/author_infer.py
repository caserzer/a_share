"""Greedy BF16 generation, with identical per-quarter prompt prefixes reused."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import tempfile

import numpy as np
import pandas as pd
import torch
import transformers
from accelerate import dispatch_model
from transformers import AutoModelForCausalLM, AutoTokenizer, DynamicCache

from author_inputs import HOME, MODEL_REV, CODE_REV, parse

def write_json(path,data):
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,prefix=path.name+".",suffix=".partial",delete=False) as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
        tmp=Path(f.name)
    tmp.replace(path)

def open_model(args):
    start=time.perf_counter()
    torch.set_num_threads(args.threads)
    local=Path(args.model)
    if not (local/"model-00004-of-00004.safetensors").is_file():
        raise RuntimeError("checkpoint incomplete")
    tokenizer=AutoTokenizer.from_pretrained(local,local_files_only=True)
    model=AutoModelForCausalLM.from_pretrained(local,local_files_only=True,torch_dtype=torch.bfloat16,
                                               low_cpu_mem_usage=True,attn_implementation="sdpa")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable to this process; use the managed GPU execution entry point")
    # Explicit static partition. The CPU-resident block computes on the CPU, avoiding repeated parameter transfers.
    # The dispatch hooks move activations and position embeddings; KV cache tensors stay with their layer.
    mapping={"model.embed_tokens":"cpu","model.norm":0,"lm_head":0,"model.rotary_emb":"cpu"}
    for j in range(model.config.num_hidden_layers):
        mapping[f"model.layers.{j}"]=0 if j>=model.config.num_hidden_layers-args.gpu_layers else "cpu"
    model=dispatch_model(model,device_map=mapping,main_device=0 if args.stream else "cpu",
                         skip_keys=["past_key_value","past_key_values"])
    model.eval()
    receipt=dict(model_revision=MODEL_REV,source_revision=CODE_REV,dtype="bfloat16",quantization=None,
                 transformers=transformers.__version__,torch=torch.__version__,gpu=torch.cuda.get_device_name(),
                 gpu_layers=args.gpu_layers,all_layers=model.config.num_hidden_layers,load_seconds=time.perf_counter()-start,
                 generation="greedy",batch=args.batch,mode=args.mode,threads=args.threads,stream_cpu_weights_to_gpu=args.stream)
    print("model loaded",receipt,flush=True)
    return model,tokenizer,receipt


def chat_ids(tokenizer,row,mode):
    return tokenizer.apply_chat_template([{"role":"system","content":row.system},{"role":"user","content":getattr(row,mode)}],
                                         tokenize=True,add_generation_prompt=True,enable_thinking=mode=="official")


def shared_prefix(token_lists):
    import os.path
    return os.path.commonprefix(token_lists)


def copy_cache(pairs,count):
    return DynamicCache.from_legacy_cache(tuple((k.expand(count,-1,-1,-1),v.expand(count,-1,-1,-1)) for k,v in pairs))


@torch.inference_mode()
def run(args):
    model,tokenizer,receipt=open_model(args)
    profiles=json.loads((HOME/"profiles.json").read_text())
    tab=pd.read_parquet(HOME/"prompts.parquet").sort_values("signal_date")
    tab=tab[tab.signal_date.between(args.start,args.end)]
    tab["priority"]=~tab.execution.dt.year.eq(2025)
    tab=tab.sort_values(["priority","signal_date"])
    if args.limit:tab=tab.iloc[:args.limit]
    reldir="probes" if args.probe else "responses"
    dest=HOME/reldir/args.mode
    dest.mkdir(exist_ok=True,parents=True)
    write_json(dest/"runtime.metadata",receipt)
    device=torch.device("cuda:0" if args.stream else "cpu")
    stop=set(model.generation_config.eos_token_id)
    for (_,q),group in tab.groupby(["priority","quarter"],sort=False):
        rows=[]
        for r in group.itertuples():
            path=dest/(str(r.signal_date.date())+".json")
            if not path.exists():
                rows.append(r)
                continue
            saved=json.loads(path.read_text())
            fingerprint=hashlib.sha256(getattr(r,args.mode).encode()).hexdigest()
            if (saved["prompt_sha256"]!=fingerprint or saved["model_revision"]!=MODEL_REV
                or saved["source_revision"]!=CODE_REV or saved["mode"]!=args.mode or saved["probe"]!=args.probe):
                raise ValueError(f"Existing response has different inputs or weights: {path}")
        if not rows:continue
        ids=[chat_ids(tokenizer,r,args.mode) for r in rows]
        prefix=shared_prefix(ids)
        # Keep at least one suffix token to obtain its next-token logits independently.
        prefix=prefix[:min(len(x)-1 for x in ids)]
        prefix_time=time.perf_counter()
        o=model(input_ids=torch.tensor([prefix],device=device),use_cache=True,logits_to_keep=1)
        cache=o.past_key_values.to_legacy_cache()
        del o
        print(q,"prefix",len(prefix),"seconds",round(time.perf_counter()-prefix_time,2),flush=True)
        for k in range(0,len(rows),args.batch):
            batch=rows[k:k+args.batch]; n=len(batch)
            suffixes=[s[len(prefix):] for s in ids[k:k+n]]
            width=max(map(len,suffixes))
            toks=np.full((n,width),tokenizer.pad_token_id,dtype=np.int64)
            mask=np.ones((n,len(prefix)+width),dtype=np.int64)
            for j,s in enumerate(suffixes):
                toks[j,-len(s):]=s
                mask[j,len(prefix):len(prefix)+width-len(s)]=0
            token=torch.as_tensor(toks,device=device)
            attn=torch.as_tensor(mask,device=device)
            state=copy_cache(cache,n)
            outputs=[[] for _ in batch]; done=np.zeros(n,dtype=bool)
            start=time.perf_counter()
            for step in range(args.max_new):
                pos=attn.cumsum(-1).sub(1).clamp_min(0)[:,-token.shape[1]:]
                logits=model(input_ids=token,attention_mask=attn,position_ids=pos,
                             past_key_values=state,use_cache=True,logits_to_keep=1)
                state=logits.past_key_values
                token=logits.logits[:,-1].argmax(dim=-1,keepdim=True).to(device)
                fresh=token.view(-1).tolist()
                del logits
                for j,num in enumerate(fresh):
                    if not done[j]:
                        outputs[j].append(num); done[j]=num in stop
                if done.all():
                    break
                attn=torch.cat((attn,torch.ones((n,1),device=device,dtype=attn.dtype)),dim=1)
            seconds=time.perf_counter()-start
            for j,row in enumerate(batch):
                raw=tokenizer.decode(outputs[j],skip_special_tokens=True).strip()
                f=parse(raw,profiles[q]["candidates"],args.mode) if done[j] else None
                write_json(dest/(str(row.signal_date.date())+".json"),
                           dict(signal_date=str(row.signal_date.date()),execution=str(row.execution.date()),quarter=q,
                                model_revision=MODEL_REV,source_revision=CODE_REV,mode=args.mode,
                                prompt_sha256=hashlib.sha256(getattr(row,args.mode).encode()).hexdigest(),
                                raw_response=raw,selected=f,decode_complete=bool(done[j]),input_tokens=len(ids[k+j]),
                                output_tokens=len(outputs[j]),batch_seconds=seconds,batch_size=n,probe=args.probe))
            del state
            print("decoded",q,str(batch[-1].signal_date.date()),n,step+1,round(seconds,2),flush=True)
        del cache


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--model",default="/tmp/ep44_finstep_bf16")
    p.add_argument("--mode",choices=["official","compact"],default="compact")
    p.add_argument("--batch",type=int,default=8)
    p.add_argument("--gpu-layers",type=int,default=13)
    p.add_argument("--threads",type=int,default=10)
    p.add_argument("--limit",type=int,default=0)
    p.add_argument("--start",default="2021-01-08")
    p.add_argument("--end",default="2026-10-09")
    p.add_argument("--max-new",type=int,default=96)
    p.add_argument("--probe",action="store_true")
    p.add_argument("--stream",action="store_true")
    run(p.parse_args())

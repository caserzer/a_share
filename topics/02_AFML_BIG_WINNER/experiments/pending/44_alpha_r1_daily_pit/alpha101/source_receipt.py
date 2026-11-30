"""Hash local factor sources and verified Hugging Face files."""
import argparse
from pathlib import Path
import hashlib
import json
from materialize import HERE,PRIVATE,ROOT,MARKET800,IND,OUT
from author_inputs import CODE_REV,MODEL_REV
from fetch_model import verified


def digest(path):
    with path.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()


def source_receipt(args):
    cap=next(ROOT.glob("43_*/outputs/sources"))
    paths=[HERE/"formulae.json",HERE/"author_formulae.json",
           IND/"industry_v1/members.parquet",IND/"extension_v2/sources/legacy_members.parquet",
           IND/"extension_v2/sources/legacy_catalog.parquet",
           next(ROOT.glob("38_*/three_track/results/wide_price_inputs.csv")),
           next(ROOT.glob("38_*/three_track/results/effective800.parquet")),
           next(ROOT.glob("30_*/outputs/pit_v5/release.json"))]
    paths += [PRIVATE/(x+".parquet") for x in ["open","close","high","low","volume","money","daily_members","qfq_close"]]
    paths += [MARKET800/(x+".parquet") for x in ["open","close","volume","money","qfq_close"]]
    paths += sorted(cap.glob("cap_*.parquet"))
    inputs=[dict(path=str(p),bytes=p.stat().st_size,sha256=digest(p)) for p in paths]
    (OUT/"source_fingerprints.json").write_text(json.dumps(inputs,ensure_ascii=False,indent=1)+"\n")
    hf=json.loads(args.metadata.read_text())
    assert hf["sha"]==MODEL_REV
    files=[]
    for item in hf["siblings"]:
        name=item["rfilename"]
        path=args.model/name
        if not path.is_file():continue
        observed=digest(path)
        assert path.stat().st_size==item["size"] and (observed==item["lfs"]["sha256"] if item.get("lfs") else verified(path,item))
        files.append(dict(file=name,bytes=path.stat().st_size,sha256=observed,hub_blob_oid=item["blobId"]))
    rec=dict(author_repository=f"https://github.com/FinStep-AI/Alpha-R1/tree/{CODE_REV}",
             code_commit=CODE_REV,code_timestamp="2026-09-08T04:14:31Z",
             archive_sha256=digest(args.archive),formula_paper="https://arxiv.org/abs/1601.00991v3",
             formula_pdf_sha256=digest(args.paper),weights=f"https://huggingface.co/FinStep/Alpha-R1/tree/{MODEL_REV}",
             weights_revision=MODEL_REV,model_updated=hf["lastModified"],cache_path=str(args.model),
             model_8b_files=files,full_weight_shards=sum("safetensors" in r["file"] and "index" not in r["file"] for r in files),
             author_grpo_training="2024",author_linear_training="2020-2023",author_reported_test="2025",
             ep44_grpo_retrained=False,weight_vintage="retrospective modern checkpoint",
             date_note="before revision belongs to retrospective inference; entire EP44 evaluation predates registration",
             endpoint_probe=dict(http=206,content_range="bytes 0-31/4994631776"))
    (OUT/"author_source_receipt.json").write_text(json.dumps(rec,indent=2)+"\n")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--metadata",type=Path,default=Path("/tmp/ep44_alpha_r1_hf.json"))
    p.add_argument("--paper",type=Path,default=Path("/tmp/ep44_alpha101.pdf"))
    p.add_argument("--archive",type=Path,default=Path("/tmp/ep44_finstep_author.tar.gz"))
    p.add_argument("--model",type=Path,default=Path("/tmp/ep44_finstep_bf16"))
    source_receipt(p.parse_args())

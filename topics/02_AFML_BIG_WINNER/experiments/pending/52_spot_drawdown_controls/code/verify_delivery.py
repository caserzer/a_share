"""Seal or verify all EP52 sources, account shards and delivered results."""
import argparse
import hashlib
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"execution_r1"
MANIFEST=BASE/"delivery.sha256"


def inventory():
    for path in sorted(ROOT.rglob("*")):
        if path.is_file() and path!=MANIFEST and not any(
            q in (".pytest_cache","__pycache__") or q.startswith("stage_")
            for q in path.relative_to(ROOT).parts):
            yield path


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--seal",action="store_true")
    args=parser.parse_args()
    rows=[]
    for path in inventory():
        with path.open("rb") as stream:
            sha=hashlib.file_digest(stream,"sha256").hexdigest()
        rows.append(f"{sha}  {os.path.relpath(path,BASE)}\n")
    content="".join(rows)
    if args.seal:
        MANIFEST.write_text(content)
    elif MANIFEST.read_text()!=content:
        raise ValueError("Delivery content or file inventory differs from the seal")
    print(f"Verified {len(rows)} files; SHA-256 {hashlib.sha256(content.encode()).hexdigest()}")

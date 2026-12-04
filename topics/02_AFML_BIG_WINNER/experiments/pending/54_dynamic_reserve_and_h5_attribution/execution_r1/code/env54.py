from pathlib import Path
import hashlib
import json
import sys
import numpy as np
import pandas as pd
import yaml

RUN = Path(__file__).resolve().parents[1]
ROOT = RUN.parent
OUT = RUN / "results"
OUT.mkdir(parents=True, exist_ok=True)
CFG = yaml.safe_load((ROOT / "config.yaml").read_text())
EP53 = (ROOT / CFG["sources"]["ep53_registration"]).resolve().parent
EP52 = (ROOT / CFG["sources"]["ep52_registration"]).resolve().parent
sys.path[:0] = [str(ROOT / "code"), str(EP53 / "execution_r1/code"), str(EP53 / "code"), str(EP52 / "code")]
from books53 import rt
from statistics51 import benchmark
from books54 import historical_book, stock_for_arm, account_rules, cents, TEN_CASH
from contract54 import ep53

DAYS = rt.engine.parent.DAYS
A, B = DAYS.get_indexer(pd.to_datetime([CFG["history"]["first"], CFG["history"]["terminal_open"]]))
MID = DAYS.get_loc(pd.Timestamp(CFG["history"]["segments"][0][1]))
DATES = DAYS[A:B+1]
LEGS = ("ridge", "h5")
CUTS = (MID, B-1, B)
CAP = CFG["history"]["capital_cny"]

def digest(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def folder(name, ph):
    if name in CFG["primary"] or name in CFG["conditional"]:
        return OUT / "books" / f"p{ph}" / name
    source = EP53 if name in {"P_LEG", "P_SLEEVE"} or name.startswith(("R5_", "R10_")) else EP52
    return source / "execution_r1/results/books" / f"p{ph}" / name

def read(name, ph, table):
    return pd.read_parquet(folder(name, ph) / (table + ".parquet"))

def csv(name, rows):
    pd.DataFrame(rows).to_csv(OUT / (name + ".csv"), index=False)

def parquet(name, rows):
    pd.DataFrame(rows).to_parquet(OUT / (name + ".parquet"), index=False, compression="zstd")

def jsonout(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n")

def seats(rs, ph):
    h = CFG["history"]
    return {"ridge": tuple(h["ridge_r10"][f"seats_p{ph}"] if rs == 10 else h["ridge_r5"]["seats"]),
            "h5": tuple(h["h5"]["seats"])}

def active(i, rs, ph):
    elapsed = i-A
    slots = {"h5": elapsed % 5}
    if rs == 10:
        slots["ridge"] = elapsed % 10
    elif elapsed >= ph and (elapsed-ph) % 2 == 0:
        slots["ridge"] = ((elapsed-ph)//2) % 5
    return slots

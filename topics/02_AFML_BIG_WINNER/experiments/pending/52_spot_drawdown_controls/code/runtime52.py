"""Run the frozen EP51 settlement engine and preserve independently audited spot books."""
from pathlib import Path
import json
import os
import sys
import tempfile

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/"execution_r1/results"
PENDING = ROOT.parent
EP51 = next(PENDING.glob("51_*"))
sys.path.insert(0, str(EP51/"execution_r1/code"))
import engine51 as engine
from audit51 import audit

CONFIG = yaml.safe_load((ROOT/"config.yaml").read_text())
CAP = engine.CAP
TABLES = ("daily", "sleeves", "orders", "flows", "custody", "actions", "transfers",
          "budgets", "selections", "corridor", "caps")


def folder(name, phase):
    return OUT / "books" / f"p{phase}" / name


def spec(name):
    if name.startswith("K"):
        return {"limit": int(name[1:])/100, "label": f"固定股票上限 {int(name[1:])}%"}
    return CONFIG["arms"][name]


def parent_folder(name, phase):
    base = EP51/"execution_r1/results"
    return base / {
        "C00":f"grid/p{phase}/t30/drift/drift", "C01":f"grid/p{phase}/t30/fixed/w05",
        "C02":f"diagnostics/C_2step_proxy/p{phase}/s5_15_R350_H150/capped",
        "C03":f"diagnostics/C_2step_proxy/p{phase}/s5_15_R350_cash150/original"}[name]


class FixedCap(engine.Book):
    def __init__(self, ctx, phase, limit):
        super().__init__(ctx, "C_2step_proxy", phase, 30, "drift", None, capped=True)
        self.cap_fraction = limit

    def limit(self, nav):
        return int(round(nav*100) * int(round(100*self.cap_fraction)) // 100)


def plain_book(ctx, name, phase):
    cfg = spec(name)
    if "limit" in cfg:
        return FixedCap(ctx, phase, cfg["limit"])
    reserve = int(CAP*cfg.get("reserve",0))
    target = round(30*(1-cfg.get("reserve",0)))
    if name == "C03":
        target, reserve = 0, 1500000
    return engine.Book(ctx, "C_2step_proxy", phase, target,
                       "fixed" if name=="C01" else "drift",5 if name=="C01" else None,
                       reserve=reserve,capped=(name=="C02"))


def save_book(book, name, phase, codepaths):
    dest = folder(name,phase)
    for i in range(book.a,book.b+1):
        book.step(i)
    columns = engine.SCHEMA | engine.EXTRA
    frames = {k:pd.DataFrame.from_records(book.log.pop(k,[]),columns=columns[k].split()) for k in TABLES}
    errors = audit(book,frames)
    parity = []
    if name in ("C00","C01","C02","C03"):
        frozen = parent_folder(name,phase)
        for k,f in frames.items():
            path = frozen/(k+".parquet")
            if path.exists():
                pd.testing.assert_frame_equal(f,pd.read_parquet(path),check_exact=True,check_dtype=False)
                parity.append(k)
            else:
                assert f.empty, k
    if hasattr(book,"supplement"):
        book.supplement(frames)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix="stage_") as temp:
        stage = Path(temp)/name
        stage.mkdir()
        hashes = {}
        for k,f in frames.items():
            if f.empty and k in ("caps", "decisions", "treasury_orders"):
                continue
            path = stage/(k+".parquet")
            f.to_parquet(path,index=False,compression="zstd")
            hashes[path.name] = engine.digest(path)
        engine.jsonwrite(stage/"receipt.json",dict(name=name,phase=phase,
            registration=engine.digest(ROOT/"registration.sha256"),spec=spec(name),
            dependencies={s.name:engine.digest(s) for s in codepaths},files=hashes,
            stock_audit=errors,ep51_exact=parity,days=len(frames["daily"])))
        os.rename(stage,dest)


def complete(name, phase, codepaths):
    dest = folder(name,phase)
    if not dest.exists():
        return False
    receipt=json.loads((dest/"receipt.json").read_text())
    if (receipt["registration"] != engine.digest(ROOT/"registration.sha256")
            or receipt["dependencies"] != {q.name:engine.digest(q) for q in codepaths}):
        raise RuntimeError(f"Existing receipt belongs to another specification or implementation: {dest}")
    return True

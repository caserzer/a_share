from pathlib import Path
import sys
import numpy as np
import pandas as pd

RUN = Path(__file__).resolve().parents[1]
ROOT = RUN.parent
OUT = RUN / "results"
sys.path[:0] = [str(ROOT / "execution_r2/code"), str(ROOT / "code")]
import account48 as parent
from account48 import DAYS
from paths47 import PRIVATE
from f0 import E46, E47

sys.path.insert(0, str(E46 / "followup_v2/code"))
from base import full_index, monthly
from followup_contract import *

SEALED = ROOT / "execution_r2/results"
CAP = 20_000_000
ARMS = ["A", "H5_T10", "H5_liq_T10", "B", "M2", "M2_liq"]


def save(frame, name):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".csv":
        frame.to_csv(path, index=False)
    else:
        frame.to_parquet(path, index=False, compression="zstd")


def book(arm, cap, seg):
    rel = Path("books") / arm / str(cap) / str(seg)
    return (SEALED if (SEALED / rel).exists() else OUT) / rel


def phase_leg(arm, phase):
    if arm.startswith("H5"):
        return np.full(np.shape(phase), "h5")
    return np.where((np.asarray(phase) >= 10) & arm.startswith("M2"), "h5", "ridge")


def risk(d):
    t = d.copy().iloc[:-1].set_index("date")
    t.index = pd.to_datetime(t.index)
    b = full_index().reindex(t.index)
    assert b.notna().all()
    t["account"] = t.nav.pct_change()
    t["benchmark"] = b.pct_change()
    t["active"] = t.account - t.benchmark
    return t.dropna(subset=["active"])


def ir(r):
    return np.sqrt(252) * r.mean() / r.std() if len(r) > 1 and r.std() > 0 else np.nan

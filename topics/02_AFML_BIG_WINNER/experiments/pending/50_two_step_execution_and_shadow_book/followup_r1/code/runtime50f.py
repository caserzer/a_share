"""Paths, book keys and typed output for the EP50 follow-up delivery."""

from pathlib import Path
import sys
import json
import numpy as np
import pandas as pd

RUN = Path(__file__).resolve().parents[1]
ROOT, OUT = RUN.parent, RUN / "results"
sys.path.insert(0, str(ROOT / "execution_r1/code"))
import environment50 as env  # noqa: E402

fc = env.module("ep50_followup", "followup50_contract.py")
verify = env.module("verify_ep50_followup", "verify_followup.py")
from books50 import Book, SCHEMA, cents, holdings, load_market, prices  # noqa: E402,F401
from portfolio49 import targets, open_clear  # noqa: E402,F401

parent = env.parent
CLOCKS = ["C_2step_proxy", "C_2step_strict", "D_close", "raw_close", "raw_open"]
MODES = ["drift", "band"]
CAP = 5_000_000


def matrix():
    for clock in CLOCKS + ["D_nextopen"]:
        for mode in MODES:
            for phase in (0, 1):
                yield clock, mode, phase, "base"
    for clock in ("C_2step_proxy", "C_2step_strict", "raw_close", "raw_open"):
        for mode in MODES:
            yield clock, mode, 0, "tariff"


def bookpath(task):
    return OUT / "books" / "_".join(map(str, task))


def oldpath(clock, mode, phase=0, variant=None):
    return (
        env.OUT
        / "arms"
        / f"5000000_C5_scaled_nosub_{clock}_{phase}_0_{variant or ('band' if mode == 'band' else 'base')}"
    )


def save(frame, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".csv":
        frame.to_csv(path, index=False)
    else:
        frame.to_parquet(path, index=False, compression="zstd")


def jsonout(obj, path):
    path.write_text(
        json.dumps(
            obj,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
            default=lambda v: v.item() if isinstance(v, np.generic) else str(v),
        )
        + "\n"
    )


def issue_event(old, new, sent):
    if not new.direction:
        return False
    return old.direction != new.direction or old.remaining_cents - sent <= 0


def receiver_tranches(source, sent, nr, nh):
    offset, count = (nr, nh) if source < nr else (0, nr)
    q, rem = divmod(sent, count)
    return [(offset + k, q + int(k < rem)) for k in range(count) if q or k < rem]


def read_book(task, name):
    path = bookpath(task)
    local = path / (name + ".parquet")
    if local.exists():
        return pd.read_parquet(local)
    meta = json.loads((path / "source.json").read_text())
    return pd.read_parquet(ROOT / meta["sealed_source"] / (name + ".parquet"))

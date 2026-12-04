from pathlib import Path
import sys
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "execution_r1/results"
OUT.mkdir(exist_ok=True, parents=True)
CFG = yaml.safe_load((ROOT / "config.yaml").read_text())
sys.path.insert(0, str(ROOT / "code"))
from books53 import rt
from statistics51 import benchmark
from diagnostics53 import (
    quarter_windows,
    stock_friction,
    assert_static_parity,
    external_buy_lot_cny,
)


def old(name, phase):
    return rt.folder(name, phase)


def folder(name, phase):
    return OUT / "books" / f"p{phase}" / name


def read(path, name):
    return pd.read_parquet(path / (name + ".parquet"))


def csv(name, rows):
    pd.DataFrame(rows).to_csv(OUT / (name + ".csv"), index=False)

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "execution_r2/code"))
from equity46 import (
    book43,
    target_grid,
    windows,
    full_index,
    pd,
    np,
    E42,
    E43,
    E44,
    E45,
    RESULT,
    FEE,
    common,
    staggered,
    monthly,
    check,
)
from statistics46 import contrasts

OUT = ROOT / "followup_v2/results"


def save(name, frame):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".csv":
        frame.to_csv(path, index=False)
    else:
        frame.to_parquet(path, index=False, compression="zstd")


def sample_months(m, d, end):
    return monthly(d.iloc[:-1] if d.index[-1] == end else d, m.days).reset_index()

from pathlib import Path
import sys

RUN = Path(__file__).resolve().parents[1]
REG = RUN.parent
PENDING = REG.parent
E42, E43, E44, E45 = [next(PENDING.glob(f"{i}_*")) for i in range(42, 46)]
RESULT = RUN / "results"
sys.path.insert(0, str(E45 / "followup_r2/code"))
from env45 import FEE, market, target_grid, windows, full_index
import numpy as np
import pandas as pd

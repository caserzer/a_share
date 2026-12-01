"""Execute the M2 preflight or gated registered arms using fork-shared market data."""

import multiprocessing as mp
import sys
import pandas as pd
from account48 import F0, RESULT, Market, frames, replay


def task(args):
    replay(market, groups, *args)


if __name__ == "__main__":
    mode = sys.argv[1]
    assert (F0 / "unit_parity.csv").exists() and (F0 / "cny_parity.csv").exists()
    if mode == "bridge":
        pairs = [("M2", 20000000)]
    elif mode == "registered":
        gate = pd.read_csv(F0 / "bridge_gate.csv")
        assert len(gate) == 2 and gate.passed.all()
        pairs = [
            (arm, cap)
            for cap in [2000000, 5000000, 10000000, 20000000]
            for arm in ["A", "B", "B_lin", "M2", "M2_liq"]
            if (arm, cap) != ("M2", 20000000)
        ]
        pairs += [(arm, 20000000) for arm in ["B_unfilt", "B_exit5", "H5_T10"]]
        pairs += [
            (arm, cap)
            for cap in [5000000, 20000000]
            for arm in ["S1_low_only", "S1_adv_two_thirds", "M2_liq_strict_top10_cash"]
        ]
    else:
        raise ValueError(mode)
    if len(sys.argv) > 2:
        pairs = [pair for pair in pairs if pair[0] in sys.argv[2:]]
        assert pairs
    market = Market("300")
    groups = frames(market)
    pd.Series(market.symbols, name="instrument").to_csv(
        RESULT / "symbols.csv", index_label="j"
    )
    with mp.get_context("fork").Pool(min(6, len(pairs) * 2)) as workers:
        workers.map(
            task, [(arm, cap, seg) for arm, cap in pairs for seg in [1, 2]], chunksize=1
        )

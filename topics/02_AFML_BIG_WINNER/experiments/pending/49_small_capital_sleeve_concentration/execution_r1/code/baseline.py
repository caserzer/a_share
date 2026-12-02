"""Execute the registered six-book parity gate in an independent directory."""

import multiprocessing as mp
import pandas as pd
from inputs49 import OUT, ROOT, parent, verify


def job(spec):
    parent.replay(market, groups, "M2_liq", *spec)


if __name__ == "__main__":
    verify.verify(ROOT / "registration.sha256")
    market = parent.Market("300")
    groups = parent.frames(market)
    assert len(groups) == 1389 and sum(len(g.r) for g in groups.values()) == 407372
    parent.RESULT = OUT
    OUT.mkdir(exist_ok=True)
    pd.Series(market.symbols, name="instrument").to_csv(
        OUT / "symbols.csv", index_label="j"
    )
    with mp.get_context("fork").Pool(6) as pool:
        pool.map(
            job, [(cap, seg) for cap in (2000000, 5000000, 20000000) for seg in (1, 2)]
        )
    verify.verify_baseline_replay(OUT)
    print("EP49 F0: six baseline books reconciled", flush=True)

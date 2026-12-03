from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import json
import multiprocessing as mp
import pandas as pd
from environment50 import OUT, ROOT, parent, verify


def run(spec):
    parent.replay(market, groups, "M2_liq", *spec)


if __name__ == "__main__":
    count = verify.verify(ROOT / "registration.sha256")
    receipt = OUT / "P2/acceptance.json"
    if not receipt.exists():
        with receipt.open("x") as f:
            json.dump(
                dict(
                    accepted_at=datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                    registration_sha256=hashlib.sha256(
                        (ROOT / "registration.sha256").read_bytes()
                    ).hexdigest(),
                ),
                f,
                indent=2,
            )
    market = parent.Market("300")
    groups = parent.frames(market)
    parent.RESULT = OUT
    pd.Series(market.symbols, name="instrument").to_csv(
        OUT / "symbols.csv", index_label="j"
    )
    with mp.get_context("fork").Pool(6) as pool:
        pool.map(
            run, [(cap, s) for cap in (2000000, 5000000, 20000000) for s in (1, 2)]
        )
    verify.verify_baseline_replay(OUT)
    (OUT / "F0_parity.json").write_text(
        json.dumps(dict(registered_files=count, replayed_books=6, status="pass"))
    )

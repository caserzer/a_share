"""Inspect local historical data catalogues for the registered auction, quote and tape fields."""

from pathlib import Path
import json
import os
import pyarrow.parquet as pq
from environment50 import ROOT, OUT, verify


def inventory():
    roots = [
        ROOT.parents[3],
        Path.home() / ".cache/a_share",
        Path.home() / "code/golden_loop_artifacts",
        Path.home() / "code/a_share_explore",
    ]
    results, candidates, unreadable = {}, [], []
    required = set(verify.INTRADAY_REQUIRED_COLUMNS)
    for root in roots:
        seen = 0
        for path, dirs, names in os.walk(root):
            dirs[:] = [
                d
                for d in dirs
                if d not in (".git", ".venv", "node_modules", "__pycache__")
                and Path(path, d) != ROOT / "execution_r1"
            ]
            for name in names:
                if not name.endswith(".parquet"):
                    continue
                f = Path(path, name)
                seen += 1
                try:
                    cols = set(pq.read_schema(f).names)
                except Exception:
                    unreadable.append(str(f))
                    continue
                if cols & {
                    "early_trades",
                    "cont_ref_asof_ms",
                    "call_volume_shares",
                    "best_ask",
                    "ask_price1",
                    "bid_price1",
                    "trade_time_ms",
                }:
                    candidates.append(
                        dict(
                            path=str(f),
                            overlap=sorted(cols & required),
                            complete=required <= cols,
                        )
                    )
        results[str(root)] = seen
    (OUT / "F0_source_inventory.json").write_text(
        json.dumps(
            dict(parquet_counts=results, candidates=candidates, unreadable=unreadable),
            indent=2,
        )
    )


if __name__ == "__main__":
    inventory()

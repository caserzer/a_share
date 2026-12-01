"""Build the item-level index and record the non-secret market evidence used by the replays."""

import hashlib
import json
import pandas as pd
from f0 import ROOT, E46, E47
from account48 import RESULT
from paths47 import PRIVATE, WIDE
from features47 import D2


def run():
    import platform
    import subprocess
    from importlib.metadata import version

    runtime = {
        "python": platform.python_version(),
        "packages": {
            name: version(name) for name in ["numpy", "pandas", "pyarrow", "matplotlib"]
        },
        "repository_head_at_run": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "frozen_registration_sha256": hashlib.sha256(
            (ROOT / "registration.sha256").read_bytes()
        ).hexdigest(),
    }
    (RESULT / "runtime.json").write_text(json.dumps(runtime, indent=2) + "\n")
    runs = []

    def add(item, status, details, file):
        assert (RESULT / file).is_file(), file
        runs.append(dict(item=item, status=status, detail=details, evidence=file))

    for label, file, scope in [
        (
            "universe",
            "F0/coverage.csv",
            "Ridge/H5 common eligible stocks and signal-close clock",
        ),
        (
            "raw_liquidity",
            "F0/raw_features_parity.csv",
            "Recomputed Amihud/ADV matched frozen records",
        ),
        ("unit_baselines", "F0/unit_parity.csv", "Three accounts, both segments"),
        (
            "EP47_A_native",
            "F0/cny_parity.csv",
            "Three capital tiers and two segments, all original tables",
        ),
        (
            "EP48_A_engine",
            "F0/general_engine_A.csv",
            "Six NAV, cash, custody and fee paths verified",
        ),
        (
            "broker_examples",
            "F0/tests.txt",
            "Registered tests, plus disjoint multi-day cash/dividend fixture in validate48.py",
        ),
        (
            "EP46_RMB_mix",
            "F0/legacy_parity.csv",
            "Original five source tables per segment",
        ),
        (
            "M2_RMB_bridge",
            "F0/bridge_gate.csv",
            "15 sleeves, seven within-open bridge stages, independent cents/shares reconciliation",
        ),
    ]:
        add("F0/" + label, "verified", scope, file)
    cs = pd.read_csv(RESULT / "comparisons.csv")
    for x in cs[cs.stage == "all"].itertuples():
        kind = (
            "S1"
            if x.comparison.startswith(("S1_", "M2_liq_strict"))
            else ("L1" if x.capital == 20000000 else "C1")
        )
        add(
            f"{kind}/{x.comparison}/{x.capital}",
            "evaluated",
            f"{x.n} paired months, bp={x.bp:.6f} CI=[{x.lower:.6f},{x.upper:.6f}]",
            "comparisons.csv",
        )
    for x in pd.read_csv(RESULT / "capacity.csv").itertuples():
        add(
            f"C1/{x.arm}/{x.basis}",
            "evaluated",
            f"Minimum passing tested capital CNY {x.min_passing_CNY}",
            "capacity.csv",
        )
    for name, filename in [
        ("same_state_gate", "M1_gate_counts.csv"),
        ("replacement", "M1_replacement_counts.csv"),
        ("seat_returns", "M1_windows.csv"),
        ("realized_attribution", "M1_pnl.csv"),
        ("risk_and_beta", "risk.csv"),
        ("paired_risk_intervals", "risk_intervals.csv"),
        ("halfway_relay", "relay_checks.csv"),
    ]:
        add("M1/" + name, "evaluated", "Historical diagnostic", filename)
    decision = json.loads((RESULT / "decision.json").read_text())
    add(
        "L1/nomination",
        decision["historical"],
        "Conjunction of all preregistered gates",
        "decision.json",
    )
    add(
        "C1/5m",
        decision["capacity_5m"],
        "Both segments compared with same tier M2",
        "decision.json",
    )
    add("Forward", "not_started", "Historical nomination failed", "decision.json")
    pd.DataFrame(runs).to_csv(RESULT / "run_register.csv", index=False)
    inputs = [
        *E47.glob("execution_r2/sources/dividend/*.json.gz"),
        E47 / "execution_r2/sources/ep46_followup_v2/sources/daily.parquet",
        E47 / "execution_r2/sources/ep46_followup_v2/sources/stock_basic.parquet",
        D2 / "corporate_actions.parquet",
        D2 / "rights_issues.parquet",
        WIDE / "limits/daily.parquet",
        PRIVATE / "net_excess_20261116/H00300.CSI.json",
        PRIVATE / "market.parquet",
        PRIVATE / "limits/daily.parquet",
        PRIVATE / "suspensions/daily.parquet",
        *[
            PRIVATE / (k + ".parquet")
            for k in [
                "close",
                "open",
                "qfq_close",
                "qfq_open",
                "opening_trade_status_v2",
                "vendor_trade_status",
                "volume",
                "money",
                "turnover_rate",
            ]
        ],
        *E46.glob("followup_v2/results/sources/*.parquet"),
        *E47.glob("execution_r2/code/*.py"),
        *E46.glob("execution_r2/code/*.py"),
        *E46.glob("followup_v2/code/*.py"),
    ]
    import os

    with (RESULT / "F0/input_hashes.sha256").open("w") as out:
        for p in sorted(set(inputs)):
            with p.open("rb") as f:
                sha = hashlib.file_digest(f, "sha256").hexdigest()
            out.write(f"{sha}  {os.path.relpath(p, ROOT)}\n")


if __name__ == "__main__":
    run()

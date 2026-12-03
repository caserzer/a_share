"""Check EP52's immutable specification and the source files it references."""
import argparse
import hashlib
import json
import os
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[4]
PENDING = ROOT.parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def upstream():
    patterns = ["51_*/registration.sha256", "51_*/execution_r1/delivery.sha256",
                "51_*/code/*.py", "51_*/execution_r1/code/*.py",
                "50_*/followup_r1/results/F0/input_hashes.csv",
                "50_*/followup_r1/results/daily_accounts.parquet", "50_*/code/*.py",
                "50_*/followup_r1/code/*.py", "50_*/execution_r1/code/*.py",
                "49_*/execution_r1/code/*.py", "48_*/execution_r2/code/*.py",
                "48_*/execution_r2/results/F0/universe.parquet",
                "48_*/followup_r1/results/F0_data/attribution_panel.parquet",
                "47_*/execution_r2/code/*.py", "36_*/private/qfq_close.parquet",
                "36_*/private/net_excess_20261116/H00300.CSI.json",
                "38_*/rounds/95_announced_unlock/results/{name}"]
    paths = set()
    for pat in patterns[:-1]:
        matches = list(PENDING.glob(pat))
        if not matches:
            raise FileNotFoundError(pat)
        paths.update(matches)
    for name in ("documents.csv", "manual.csv", "windows.csv"):
        paths.add(next(PENDING.glob(patterns[-1].format(name=name))))
    paths.add(Path.home()/".cache/a_share/ep32/industry_v1/members.parquet")
    ep = next(PENDING.glob("51_*/execution_r1/results"))
    for ph in (0,1):
        for folder in (f"grid/p{ph}/t30/drift/drift", f"grid/p{ph}/t30/fixed/w05",
                       f"diagnostics/C_2step_proxy/p{ph}/s5_15_R350_H150/capped",
                       f"diagnostics/C_2step_proxy/p{ph}/s5_15_R350_cash150/original"):
            paths.update((ep/folder).glob("*.parquet"))
            paths.add(ep/folder/"receipt.json")
    return paths


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seal", action="store_true")
    args = parser.parse_args()
    file = ROOT/"registration.sha256"
    if args.seal:
        if file.exists() or any((ROOT/"execution_r1/results").iterdir()):
            raise RuntimeError("Registration already exists or results directory is populated")
        files = upstream() | {ROOT/n for n in (".gitattributes","README.md","config.yaml",
                           "code/acquire_etf.py","code/verify_registration.py")}
        files.update((ROOT/"sources/etf").glob("*"))
        file.write_text("".join(f"{digest(p)}  {os.path.relpath(p,ROOT)}\n" for p in sorted(files)))
    lines = file.read_text().splitlines()
    for line in lines:
        expected, path = line.split("  ", 1)
        if digest(ROOT/path) != expected:
            raise ValueError(path)
    previous = pd.read_csv(next(PENDING.glob("50_*/followup_r1/results/F0/input_hashes.csv")))
    for x in previous.itertuples():
        path = (REPO if x.base == "repo" else Path.home())/x.path
        if path.stat().st_size != x.bytes or digest(path) != x.sha256:
            raise ValueError(path)
    config = yaml.safe_load((ROOT/"config.yaml").read_text())
    print(json.dumps(dict(registration_sha256=digest(file), signed_files=len(lines),
        upstream_verified=len(previous), mechanisms=len(config["arms"]), phases=config["phases"])))


if __name__ == "__main__":
    main()

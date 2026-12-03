"""Record input hashes and inspect the registered materials for real ordered brokerage evidence."""

from pathlib import Path
import hashlib
import json
import subprocess
import pyarrow.parquet as pq
from runtime50f import ROOT, OUT, env, pd, verify, save, jsonout
from paths47 import PRIVATE, WIDE, RUN as EP47RUN
from features47 import D2


def run():
    repo = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], cwd=ROOT, text=True
        ).strip()
    )
    cfg = verify.read_config()
    paths = {Path(ROOT / s).resolve() for s in cfg["sources"].values()}
    for k in (
        "open",
        "close",
        "qfq_open",
        "qfq_close",
        "opening_trade_status_v2",
        "market",
    ):
        paths.add(PRIVATE / (k + ".parquet"))
    paths.update(
        [
            PRIVATE / "limits/daily.parquet",
            PRIVATE / "suspensions/daily.parquet",
            PRIVATE / "net_excess_20261116/H00300.CSI.json",
            D2 / "corporate_actions.parquet",
            D2 / "rights_issues.parquet",
            WIDE / "limits/daily.parquet",
            EP47RUN / "sources/ep46_followup_v2/sources/stock_basic.parquet",
            EP47RUN / "sources/ep46_followup_v2/sources/daily.parquet",
        ]
    )
    paths.update((EP47RUN / "sources/dividend").glob("*.json.gz"))
    ep45 = next(ROOT.parent.glob("45_*"))
    paths.update((ep45 / "followup_r2/sources/raw").glob("index_daily-*"))
    paths.update(
        [
            ROOT / "code/followup50_contract.py",
            ROOT / "code/verify_followup.py",
            ROOT / "revisions/followup/1/registration.sha256",
            ROOT / "FOLLOWUP_REGISTRATION.md",
            ROOT / "revisions/followup/1/config.yaml",
        ]
    )
    rows = []
    for f in sorted(paths):
        f = f.resolve()
        base = "repo" if f.is_relative_to(repo) else "home"
        rel = f.relative_to(repo if base == "repo" else Path.home())
        with f.open("rb") as fp:
            h = hashlib.file_digest(fp, "sha256").hexdigest()
        rows.append((base, str(rel), f.stat().st_size, h))
    save(
        pd.DataFrame(rows, columns=["base", "path", "bytes", "sha256"]),
        OUT / "F0/input_hashes.csv",
    )
    source_columns = []
    for role, loc in cfg["sources"].items():
        f = ROOT / loc
        if f.suffix == ".parquet":
            cols = pq.read_schema(f).names
        elif f.suffix == ".csv":
            cols = pd.read_csv(f, nrows=0).columns.tolist()
        elif f.suffix == ".json":
            cols = list(json.loads(f.read_text()))
        else:
            continue
        source_columns.append(dict(source=role, path=loc, fields=cols))
    prior = json.loads((env.OUT / "F0_source_inventory.json").read_text())
    proof = dict(
        registered_intraday_status=cfg["decision"]["live_execution_status"],
        registered_requirements=cfg["decision"]["intraday_evidence"],
        registered_sources_examined=source_columns,
        sealed_prior_parquet_catalog_counts=prior["parquet_counts"],
        prior_candidates=prior["candidates"],
        evidence_basis="Registered inputs include daily prices, limits, simulated orders and an acceptance receipt. No registered broker sell fill, cash confirmation, later buy quote, and buy submission/fill chain was supplied.",
        registered_tail_receipt_chains=0,
        submission_to_broker=False,
        registration_sha256=verify.sha256_or_lfs_oid(
            ROOT / "revisions/followup/1/registration.sha256"
        ),
        execution_source_git_head=subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
    )
    jsonout(proof, OUT / "F0/intraday_evidence.json")


if __name__ == "__main__":
    run()

"""Verify EP53's registry and frozen parents without calculating candidate returns."""

import argparse
import hashlib
from itertools import product
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile

import yaml

from contract53 import initial_sleeves

ROOT = Path(__file__).resolve().parents[1]
SEAL = ROOT / "registration.sha256"
LOCAL_FILES = ("README.md", "config.yaml", "code/contract53.py", "code/books53.py", "code/diagnostics53.py",
               "code/verify_registration.py", "tests/test_contract53.py", "tests/test_diagnostics53.py",
               "revisions/conftest.py")
FIRST_SEAL = "d73aae11320567794a922583e4cd3bc204a5c5cabd4687c938e991ec8086dd20"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_first_revision(config):
    previous = config["previous_registration"]
    manifest = ROOT / previous["manifest"]
    if config["revision"] != 2 or previous["sha256"] != FIRST_SEAL or digest(manifest) != FIRST_SEAL:
        raise ValueError("Archived EP53 revision 1 seal differs")
    rows = manifest.read_text().splitlines()
    for line in rows:
        expected, name = line.split("  ", 1)
        # V1 recorded upstream paths relative to the EP53 root; its own files reside in the archive.
        base = ROOT if Path(name).parts[0] == ".." else manifest.parent
        if digest(base / name) != expected:
            raise ValueError(f"Archived revision 1 source differs: {name}")
    return len(rows)


def check_registry(config):
    history = config["history"]
    phases = history["phases"]
    static = config["static_arms"]
    parking = config["parking"]["arms"]
    forward = config["forward"]
    matrix = set(product(("R5", "R10"), ("CASH", "BOND", "MIX"))) | {("R10", "FULL")}
    if {k: (v["schedule"], v["defense"]) for k, v in static.items()} != {
        f"{schedule}_{asset}": (schedule, asset) for schedule, asset in matrix
    }:
        raise ValueError("Incomplete schedule-by-defense matrix or wrong zero-reserve control")
    if phases != [0, 1] or set(parking) != {"P_LEG", "P_SLEEVE"}:
        raise ValueError("Expected both registered phases and both cash return rules")
    counts = dict(static_matrix=2 * (len(static) - 1), full_stock_control=2, parking=2 * len(parking))
    counts["total"] = sum(counts.values())
    if counts != history["expected_new_books"]:
        raise ValueError("Historical account counts disagree")
    if set(forward["tracks"]) != {"cold", "continuous"} or forward["phases"] != phases or (
        sorted(forward["candidates"]) != sorted(static)
    ):
        raise ValueError("Both forward tracks must cover the same seven structures and phases")
    scale = len(phases) * len(forward["tracks"])
    scopes = [set(forward[k]) for k in ("candidates", "reference_accounts", "band_event_controls")]
    streams = dict(zip(("candidate", "reference", "band_monitor"), [len(s) * scale for s in scopes]))
    streams["total"] = len(set.union(*scopes)) * scale
    if forward["stream_counts"] != streams or streams["total"] != 64:
        raise ValueError("Incorrect forward plan or overlap among candidate, reference and monitor accounts")

    ep52 = (ROOT / config["sources"]["ep52_delivery"]).parent.parent
    books = ep52 / "execution_r1/results/books"
    sealed_accounts = set.intersection(*(
        {p.parent.name for p in (books / f"p{phase}").glob("*/receipt.json")} for phase in phases
    ))
    diagnostics = config["sealed_diagnostics"]
    needed = (set(forward["reference_accounts"]) | set(forward["band_event_controls"])
              | set(forward["band_event_controls"].values()) | set(diagnostics["common_windows"]["accounts"])
              | set(diagnostics["g01_attribution"]["comparator_accounts"])
              | {diagnostics["g01_attribution"]["observed_account"], config["parking"]["base"]})
    if needed - sealed_accounts:
        raise ValueError(f"Missing sealed reference in at least one phase: {sorted(needed - sealed_accounts)}")
    known = set(static) | set(parking) | sealed_accounts
    for pairs in config["contrasts"].values():
        for candidate, control in pairs:
            if candidate not in static and candidate not in parking:
                raise ValueError(f"Unregistered candidate: {candidate}")
            if control not in known or candidate == control:
                raise ValueError(f"Invalid comparison: {candidate}, {control}")

    for arm, phase in product(static, phases):
        ridge, h5, reserve = initial_sleeves(config, arm, phase)
        if sum(ridge) + sum(h5) + reserve != history["capital_cny"] * 100:
            raise ValueError(f"Initial capital does not reconcile: {arm}, phase {phase}")
        if sum(h5) * 100 != (sum(ridge) + sum(h5)) * config["stock"]["corridor"]["h5_target_pct"]:
            raise ValueError(f"H5 corridor denominator differs from stock capital: {arm}")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seal", action="store_true", help="issue revision 2 once from the verified original seal")
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "config.yaml").read_text())
    archived_count = verify_first_revision(config)
    if args.seal and ((ROOT / "execution_r1").exists() or digest(SEAL) != FIRST_SEAL):
        raise ValueError("Can only promote the original seal once before execution")
    counts = check_registry(config)
    paths = sorted((*LOCAL_FILES, *config["sources"].values(), config["previous_registration"]["manifest"]))
    fingerprint = "".join(f"{digest(ROOT / path)}  {path}\n" for path in paths)
    if not args.seal and SEAL.read_text() != fingerprint:
        raise ValueError("EP53 registration or a bound source differs from the seal")
    for key in ("ep50_delivery", "ep52_delivery"):
        manifest = ROOT / config["sources"][key]
        subprocess.run(["sha256sum", "--quiet", "--check", manifest.name], cwd=manifest.parent, check=True)
        print(f"{key}: {len(manifest.read_text().splitlines())} verified files")
    if args.seal:
        with NamedTemporaryFile("w", dir=ROOT, delete=False) as stream:
            stream.write(fingerprint)
        candidate = Path(stream.name)
        candidate.chmod(0o644)
        candidate.replace(SEAL)
    print(f"Archived revision 1: {archived_count} verified entries")
    print(f"{config['id']} r{config['revision']} {config['status']} | {counts['total']} registered historical books "
          f"| {len(paths)} signed files | SHA-256 {digest(SEAL)}")


if __name__ == "__main__":
    main()

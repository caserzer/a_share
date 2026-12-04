"""Verify EP54's signed specifications, upstream receipts, and experiment inventory."""

import argparse
import fcntl
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
SEAL = ROOT / "registration.sha256"
V1_LOCAL = ("README.md", "config.yaml", "code/contract54.py", "code/books54.py", "code/gates54.py",
            "code/verify_registration.py", "tests/test_contract54.py")
V1_SHA = "ecb1d3b0d53157a004bda76896899d88d2e37ba5e5207e4c525b0b635dbe6745"
LOCAL = (*V1_LOCAL, "code/ten54.py", "code/fund54.py", "code/checks54.py", "tests/test_revision2.py",
         "revisions/conftest.py", "revisions/1/registration.sha256")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate(config):
    primary, conditional = config["primary"], config["conditional"]
    controls, defaults = config["controls"], config["rules"]["defaults"]
    names = set(controls) | set(primary) | set(conditional)
    if len(names) != len(controls) + len(primary) + len(conditional):
        raise ValueError("An account id belongs to two stages")
    phases = config["history"]["phases"]
    if config["revision"] != 2 or phases != [0, 1] or config["status"] != "REGISTERED_PENDING_EXECUTION":
        raise ValueError("Unexpected registration status or phases")
    rules = config["rules"]
    if (rules["delay_sessions"] != 3 or rules["cap_multiple"] != [5, 4] or
            rules["internal_band"]["high"] != [3, 2] or rules["internal_band"]["low"] != [3, 5]):
        raise ValueError("Cash parameters differ from the frozen operators")
    if set(config["sealed_diagnostics"]) != {"D1", "D2", "D3", "D4", "D5"}:
        raise ValueError("Incomplete sealed diagnostics")
    expected_primary = {"H5_SPLIT": ("whole", "split"), "RIDGE_SPLIT": ("split", "whole"),
                        "DELAY3": ("delayed", "delayed"), "CAP125": ("capped", "capped")}
    if set(primary) != set(expected_primary) or set(controls) != {"P_LEG", "P_SLEEVE", "P00"}:
        raise ValueError("Primary matrix and reference accounts are incomplete")
    gates = config["gate_policy"]["gates"]
    parents = {**primary, **conditional}
    effective = {name: defaults | spec["changes"] for name, spec in controls.items()}

    def resolve(name, path=()):
        if name in effective:
            return effective[name]
        if name in path or name not in parents:
            raise ValueError(f"Invalid dependency: {(*path, name)}")
        spec = parents[name]
        if name in conditional and spec["gate"] not in gates:
            raise ValueError(f"Unknown gate for {name}")
        for prior in spec.get("requires", ()):
            resolve(prior, (*path, name))
        control = resolve(spec["control"], (*path, name))
        changes = spec["changes"]
        if not changes or set(changes) - set(defaults) or any(control[key] == v for key, v in changes.items()):
            raise ValueError(f"Empty, redundant or unknown rule change for {name}")
        effective[name] = control | changes
        return effective[name]

    for name in parents:
        resolve(name)
    if any(spec["asset"] != "CNY" for n, spec in effective.items() if n not in {"TEN_BOND", "TEN_CREDIT", "TEN_CAP_BOND"}):
        raise ValueError("Unexpected reserve asset")
    if set(config["rules"]["fund"]["codes"]) != {effective[n]["asset"] for n in ("TEN_BOND", "TEN_CREDIT")}:
        raise ValueError("ETF contrast diverges from registered fund inputs")
    for name, sides in expected_primary.items():
        candidate = effective[name]
        if candidate != defaults | dict(zip(("ridge", "h5"), sides)) or primary[name]["control"] != "P_LEG":
            raise ValueError(f"Primary arm has an extra factor: {name}")
    if effective["P_SLEEVE"] != defaults | {"ridge": "split", "h5": "split"} or effective["P_LEG"] != defaults:
        raise ValueError("Wrong existing corners")
    if effective["P00"] != defaults | {"returns": "p00"} or conditional["POSTSALE"]["control"] != "P00":
        raise ValueError("Seller-timing contrast must keep original P00 refunds")
    if (conditional["POSTSALE"]["gate"] != "sale_cash" or conditional["POSTSALE"].get("requires")
            or gates["sale_cash"] != "D4_only_two_disjoint_fundable_episodes_before_5d_benchmark_loss_in_each_phase"):
        raise ValueError("POSTSALE must be decided by D4 alone")
    if (config["sealed_diagnostics"]["D3"]["material"] != dict(windows_sessions=[1, 5], min_target_drop_pp=10,
            inclusive=True, episode="first_false_to_true_of_union") or
            config["gate_policy"]["state_min_rotations_per_regime"] != 2 or
            config["sealed_diagnostics"]["D4"]["min_episodes_per_phase"] != 2):
        raise ValueError("D3/D4 inputs differ from their registered operators")
    combo = conditional["TEN_CAP_BOND"]
    if (combo["control"] != "TEN_BOND" or combo["requires"] != ["TEN_CAP"] or combo["additional_control"] != "TEN_CAP"
            or combo["gate"] != "cap_transfer" or effective["TEN_CAP_BOND"] != effective["TEN_CAP"] | {"asset": "511010.SH"}
            or effective["TEN_CAP_BOND"] != effective["TEN_BOND"] | {"ridge": "capped", "h5": "capped"}):
        raise ValueError("Ten-sleeve capacity and bond contrast changed")
    refs = config["statistics"]["ten_external_pairs"]["references"]
    if refs != ["R10_CASH", "R10_BOND", "R10_MIX"]:
        raise ValueError("Missing same-schedule sealed reference")
    if (config["deliveries"]["historical"]["depends_on_extension"] is not False or
            "exact_september_rank_parity" not in config["deliveries"]["extension"]["requires"]):
        raise ValueError("Historical and extension delivery dependencies changed")
    if len({tuple(sorted(row.items())) for row in effective.values()}) != len(effective):
        raise ValueError("Duplicate effective account")
    for a, b in config["other_primary_pairs"]:
        if a not in effective or b not in effective or a == b:
            raise ValueError("Unknown comparison")
    matrix = config["interaction"]
    if set(matrix["plus"]) != {"P_SLEEVE", "P_LEG"} or set(matrix["minus"]) != {"H5_SPLIT", "RIDGE_SPLIT"}:
        raise ValueError("Wrong signs for receiver interaction")
    expected = {"primary": 2 * len(primary), "conditional_max": 2 * len(conditional),
                "historical_max": 2 * len(parents)}
    if config["history"]["expected_new_books"] != expected or expected != dict(primary=8, conditional_max=32, historical_max=40):
        raise ValueError("Experimental counts differ")
    forward = config["forward"]
    if (set(forward["accounts"]) != set(primary) | {"P_LEG", "P_SLEEVE"} or
            set(forward["tracks"]) != {"cold", "continuous"} or forward["phases"] != phases):
        raise ValueError("Forward stream coverage differs")
    streams = list(product(forward["accounts"], forward["tracks"], phases))
    if len(set(streams)) != len(streams) or len(streams) != forward["expected_streams"]:
        raise ValueError("Wrong forward stream count")
    return expected


def verify_sources(config):
    sources = {key: ROOT / name for key, name in config["sources"].items()}
    ridge = json.loads(sources["ridge_frozen_weights"].read_text())["A"]
    if any(len(ridge[field]) != 78 for field in ("columns", "median", "mean", "sd", "coef")):
        raise ValueError("Expected the frozen 78-feature Ridge A model")
    h5 = pd.read_parquet(sources["h5_frozen_weights"])
    for quarter, cutoff in (("2026Q3", "2026-07-01"), ("2026Q4", "2026-10-01")):
        rows = h5.loc[h5.quarter == quarter]
        if len(rows) != 1 or not rows.iloc[0].latest_maturity < pd.Timestamp(cutoff):
            raise ValueError(f"Missing or invalid H5 fold for {quarter}")
        fold = rows.iloc[0]
        if not len(fold.coefficients) == len(fold.candidates) == len(fold.center) > 0:
            raise ValueError("H5 parameters have inconsistent dimensions")
    for key in ("ep52_registration", "ep53_registration"):
        base = sources[key].parent
        subprocess.run([sys.executable, "-B", "code/verify_registration.py"], cwd=base, check=True)
    for key in ("ep52_parking_registration", "ep53_delivery"):
        manifest = sources[key]
        subprocess.run(["sha256sum", "--quiet", "--check", manifest.name], cwd=manifest.parent, check=True)
    books = {key: sources[key + "_delivery"].parent / "results/books" for key in ("ep52", "ep53")}
    used = {name for item in config["sealed_diagnostics"].values() for name in item["books"]}
    used.update(ref for item in config["conditional"].values() for ref in item.get("references", ()))
    used.update(config["statistics"]["ten_external_pairs"]["references"])
    for name, phase in product(used, config["history"]["phases"]):
        matches = [base / f"p{phase}" / name / "receipt.json" for base in books.values()]
        if sum(p.is_file() for p in matches) != 1:
            raise ValueError(f"Missing or ambiguous sealed account {name} p{phase}")
    print(f"EP53 execution: {len(sources['ep53_delivery'].read_text().splitlines())} verified files")


def manifest_text(config, issuing, local=LOCAL, local_root=ROOT):
    review = config["sources"]["review"]
    repo = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, text=True).strip())
    review_path = (ROOT / review).resolve()
    git_path = review_path.relative_to(repo).as_posix()
    version = config["source_review_commit"]
    blob = subprocess.check_output(["git", "show", f"{version}:{git_path}"], cwd=repo)
    pinned_review = hashlib.sha256(blob).hexdigest()
    if issuing and digest(review_path) != pinned_review:
        raise ValueError("Published review and working review differ")
    paths = sorted((*local, *config["sources"].values()))
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate manifest path")
    return "".join(f"{pinned_review if p == review else digest((local_root if p in local else ROOT) / p)}  {p}\n"
                   for p in paths)


def verify_previous(config):
    ref = config["previous_registration"]
    if ref != {"revision": 1, "manifest": "revisions/1/registration.sha256", "sha256": V1_SHA}:
        raise ValueError("Unexpected parent registration")
    path = ROOT / ref["manifest"]
    if digest(path) != V1_SHA:
        raise ValueError("Archived revision 1 seal differs")
    old_config = yaml.safe_load((path.parent / "config.yaml").read_text())
    if manifest_text(old_config, False, V1_LOCAL, path.parent) != path.read_text():
        raise ValueError("An archived revision 1 file or its bound source differs")


def issue_revision(manifest):
    directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        if not SEAL.is_file() or digest(SEAL) != V1_SHA or any(ROOT.glob("execution*")) or (ROOT / "outputs").exists():
            raise ValueError("Only the intact revision 1 may be promoted, before execution")
        with NamedTemporaryFile("w", dir=ROOT, delete=False) as tmp:
            try:
                tmp.write(manifest)
                tmp.flush()
                os.fchmod(tmp.fileno(), 0o644)
                os.fsync(tmp.fileno())
                os.replace(tmp.name, SEAL)
                os.fsync(directory)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seal", action="store_true", help="promote verified revision 1 to revision 2 once")
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "config.yaml").read_text())
    counts = validate(config)
    verify_previous(config)
    manifest = manifest_text(config, args.seal)
    if not args.seal and manifest != SEAL.read_text():
        raise ValueError("EP54 registration or bound source differs from its seal")
    verify_sources(config)
    if args.seal:
        issue_revision(manifest)
    print(f"EP54 r{config['revision']} {config['status']} | {counts['primary']} primary, up to {counts['conditional_max']} "
          f"conditional historical books | {config['forward']['expected_streams']} forward streams | "
          f"{len(manifest.splitlines())} signed files | SHA-256 {digest(SEAL)}")


if __name__ == "__main__":
    main()

"""Verify EP48 frozen registration, every reported account and the delivery manifest."""

import argparse
import hashlib
import json
from pathlib import Path
import pandas as pd

D = Path(__file__).resolve().parent
R = D / "results"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--seal",
        action="store_true",
        help="Record already validated delivery fingerprints",
    )
    args = parser.parse_args()
    for line in (D.parent / "registration.sha256").read_text().splitlines():
        expected, name = line.split(maxsplit=1)
        assert digest(D.parent / name) == expected, name
    summary = pd.read_csv(R / "accounts.csv")
    assert len(summary) == 58 and summary.days.sum() == 29 * (1001 + 391)
    status = list((R / "books").glob("*/*/*/status.json"))
    assert len(status) == 58 and all(
        json.loads(f.read_text())["status"] == "complete" for f in status
    )
    bridge = pd.read_csv(R / "F0/bridge_gate.csv")
    assert bridge.passed.all() and bridge.days.sum() == 1392
    assert (
        summary[["cash_error", "stock_error", "nav_error", "receivable_error"]]
        .max()
        .max()
        < 0.005
    )
    assert (R / "run_register.csv").is_file() and (D / "REPORT.md").is_file()
    files = sorted(
        [
            *D.glob("*.py"),
            *D.glob("*.sh"),
            *D.glob("*.md"),
            *D.glob("code/*.py"),
            *(p for p in R.rglob("*") if p.is_file() and p.suffix != ".log"),
        ]
    )
    receipt = D / "delivery.sha256"
    if args.seal:
        receipt.write_text("".join(f"{digest(f)}  {f.relative_to(D)}\n" for f in files))
    expected = dict(
        (s.split(maxsplit=1)[1], s.split(maxsplit=1)[0])
        for s in receipt.read_text().splitlines()
    )
    assert set(expected) == {str(f.relative_to(D)) for f in files}
    for f in files:
        assert expected[str(f.relative_to(D))] == digest(f), f
    print(
        f"EP48: {len(files)} verified files, {len(status)} complete segment accounts, {bridge.days.sum()} bridge days"
    )


if __name__ == "__main__":
    main()

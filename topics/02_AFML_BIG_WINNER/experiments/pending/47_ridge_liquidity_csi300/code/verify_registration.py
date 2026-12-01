"""Verify both EP47 registration manifests without changing archived contents."""

from hashlib import file_digest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / "revisions/1"


def verify(receipt, archived=False):
    count = 0
    for line in receipt.read_text().splitlines():
        if not line.strip():
            continue
        expected, name = line.split(maxsplit=1)
        folder = OLD if archived and name in {"README.md", "config.yaml"} else ROOT
        with (folder / name).open("rb") as src:
            actual = file_digest(src, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"{receipt}: {name} checksum mismatch ({actual} != {expected})")
        count += 1
    return count


if __name__ == "__main__":
    print("Revision 1 verified:", verify(OLD / "registration.sha256", archived=True))
    print("Revision 2 verified:", verify(ROOT / "registration.sha256"))

"""Verify EP48 Follow-up Revision 1 manifest alongside sealed parent manifests."""

from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LFS_PREFIX = b"version https://git-lfs.github.com/spec/v1\noid sha256:"


def sha256_or_lfs_oid(path: Path) -> str:
    with path.open("rb") as src:
        head = src.read(128)
    if head.startswith(LFS_PREFIX):
        return head.splitlines()[1].split(b":", 1)[1].decode("ascii").strip()
    with path.open("rb") as src:
        digest = sha256()
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def verify_manifest(receipt: Path, base_dir: Path | None = None) -> int:
    count = 0
    anchor = base_dir or ROOT
    for line in receipt.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, name = line.split(maxsplit=1)
        target = anchor / name
        if not target.exists():
            raise FileNotFoundError(f"{receipt}: missing registered file {name}")
        actual = sha256_or_lfs_oid(target)
        if actual != expected:
            raise ValueError(f"{receipt}: {name} checksum mismatch ({actual} != {expected})")
        count += 1
    return count


if __name__ == "__main__":
    parent_n = verify_manifest(ROOT / "registration.sha256", ROOT)
    delivery_n = verify_manifest(ROOT / "execution_r2/delivery.sha256", ROOT / "execution_r2")
    followup_n = verify_manifest(ROOT / "revisions/followup/1/registration.sha256", ROOT)
    print(
        f"EP48 Follow-up V1: {followup_n} verified entries; "
        f"parent V2: {parent_n}; sealed delivery: {delivery_n}"
    )

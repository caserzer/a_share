"""Verify EP48 pre-execution registration manifest without modifying archived files."""

from hashlib import file_digest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LFS_PREFIX = b"version https://git-lfs.github.com/spec/v1\noid sha256:"


def sha256_or_lfs_oid(path: Path) -> str:
    with path.open("rb") as src:
        head = src.read(128)
    if head.startswith(LFS_PREFIX):
        return head.splitlines()[1].split(b":", 1)[1].decode("ascii").strip()
    with path.open("rb") as src:
        return file_digest(src, "sha256").hexdigest()


def verify(receipt: Path) -> int:
    count = 0
    for line in receipt.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, name = line.split(maxsplit=1)
        # The V1 receipt used EP48 as the base for its upstream paths.
        base = ROOT if Path(name).parts[0] == ".." else receipt.parent
        target = base / name
        if not target.exists():
            raise FileNotFoundError(f"{receipt}: missing registered file {name}")
        actual = sha256_or_lfs_oid(target)
        if actual != expected:
            raise ValueError(f"{receipt}: {name} checksum mismatch ({actual} != {expected})")
        count += 1
    return count


if __name__ == "__main__":
    total = verify(ROOT / "registration.sha256")
    archived = verify(ROOT / "revisions/1/registration.sha256")
    print(f"EP48 V2: {total} verified entries; archived V1: {archived} verified entries")

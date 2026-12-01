from pathlib import Path
import csv, hashlib, functools

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "followup_v2/results"


@functools.lru_cache(None)
def digest(path):
    if not path.is_file():
        return "MISSING"
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run():
    rows = []
    for file in [
        "registration.sha256",
        "revisions/followup/1/registration.sha256",
        "revisions/followup/2/registration.sha256",
    ]:
        for line in (ROOT / file).read_text().splitlines():
            expected, path = line.split(maxsplit=1)
            rows.append((file, path, expected, digest((ROOT / path).resolve())))
    for name in ["input", "artifact"]:
        file = f"execution_r2/{name}_sha256.csv"
        for r in csv.DictReader((ROOT / file).open()):
            rows.append(
                (
                    file,
                    r["path"],
                    r["sha256"],
                    digest((ROOT / "execution_r2" / r["path"]).resolve()),
                )
            )
    with (OUT / "verified_hashes.csv").open("w") as f:
        w = csv.writer(f)
        w.writerow(["manifest", "path", "expected", "actual"])
        w.writerows(rows)
    failures = [r[:2] for r in rows if r[2] != r[3]]
    print(len(rows), len(failures), failures[:5])
    assert not failures


if __name__ == "__main__":
    run()

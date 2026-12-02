"""Verify the bytes of sealed and additional local inputs, including Git LFS payloads."""

import gzip
import hashlib
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
import pyarrow.parquet as pq
from common48f import *
from base import E44

DATES = [
    "date",
    "signal_date",
    "trade_date",
    "signal",
    "entry_idx",
    "i",
    "ex_date",
    "in_date",
    "ann_date",
    "__index_level_0__",
]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def bounds(values, col):
    s = pd.Series(values).dropna()
    if not len(s):
        return "", ""
    if col in ["entry_idx", "i"]:
        if s.min() < 0 or s.max() >= len(DAYS):
            return "", ""
        return str(DAYS[int(s.min())].date()), str(DAYS[int(s.max())].date())
    if pd.api.types.is_numeric_dtype(s):
        return "", ""
    dt = pd.to_datetime(s, errors="coerce")
    return tuple(str(x.date()) if pd.notna(x) else "" for x in [dt.min(), dt.max()])


def inventory():
    root = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], text=True
        ).strip()
    ).resolve()
    expected = {}
    paths = set()
    for receipt, base in [
        (ROOT / "revisions/followup/1/registration.sha256", ROOT),
        (ROOT / "registration.sha256", ROOT),
        (ROOT / "execution_r2/delivery.sha256", ROOT / "execution_r2"),
        (SEALED / "F0/input_hashes.sha256", ROOT),
    ]:
        for line in receipt.read_text().splitlines():
            sha, name = line.split(maxsplit=1)
            path = (base / name).resolve()
            assert expected.get(path, sha) == sha
            expected[path] = sha
    paths.update(expected)
    sw = Path.home() / ".cache/a_share/ep32"
    paths.update(
        [
            sw / "industry_v1/members.parquet",
            sw / "extension_v2/sources/legacy_catalog.parquet",
            sw / "extension_v2/sources/legacy_members.parquet",
            PRIVATE / "daily_members.parquet",
            PRIVATE / "members/weekly.parquet",
            PRIVATE / "weights/snapshots.parquet",
            PRIVATE / "features.parquet",
            PRIVATE / "labels.parquet",
            E44 / "outputs/features/alpha101/300.parquet",
            E46 / "followup_v2/results/B5/choices_h5.parquet",
            E46 / "followup_v2/results/M4/preflight.parquet",
            E46 / "followup_v2/results/M4/no_trade_bridge.csv",
        ]
    )
    paths.update((PRIVATE / "weights").glob("*.json"))
    paths.update((PRIVATE / "style_caps_20261117").glob("*.json"))
    paths.update(
        (E47 / "execution_r2/sources/ep46_followup_v2/sources").glob("*.parquet")
    )
    paths.update((ROOT.parent).glob("42_*/state/results/scores.parquet"))
    paths.update(
        (ROOT.parent).glob("45_*/followup_r2/sources/raw/index_daily-*.json.gz")
    )
    # Read pointer identity directly from the Git tree for each LFS-filtered file.
    selected = [p for p in paths if p.is_relative_to(root)]
    rels = [str(p.relative_to(root)) for p in selected]
    attrs = subprocess.check_output(
        ["git", "check-attr", "--stdin", "filter"],
        cwd=root,
        input="\n".join(rels) + "\n",
        text=True,
    ).splitlines()
    lfs = [p for p, a in zip(selected, attrs) if a.endswith(": lfs")]
    proc = subprocess.run(
        ["git", "cat-file", "--batch"],
        cwd=root,
        input="".join("HEAD:" + str(p.relative_to(root)) + "\n" for p in lfs).encode(),
        capture_output=True,
        check=True,
    )
    import io

    buf = io.BytesIO(proc.stdout)
    oids = {}
    for p in lfs:
        hdr = buf.readline().decode().split()
        if hdr[-1] == "missing":
            continue
        body = buf.read(int(hdr[-1]))
        buf.read(1)
        match = re.search(rb"oid sha256:([a-f0-9]{64})", body)
        if match:
            oids[p] = match.group(1).decode()

    def inspect(p):
        sha = digest(p)
        assert sha == expected.get(p, sha) and sha == oids.get(p, sha), p
        rows = None
        start = end = ""
        axis = ""
        if p.suffix == ".parquet":
            f = pq.ParquetFile(p)
            rows = f.metadata.num_rows
            axis = next((c for c in DATES if c in f.schema_arrow.names), "")
            if axis:
                s = f.read(columns=[axis]).column(0).to_pandas()
                start, end = bounds(s, axis)
        elif p.name.endswith((".json", ".json.gz")):
            raw = json.loads(
                gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()
            )
            data = raw.get("data") if isinstance(raw, dict) else None
            if isinstance(data, dict) and "items" in data:
                items = data["items"] or []
                rows = len(items)
                fields = data.get("fields") or []
                axis = next((c for c in DATES if c in fields), "")
                if rows and axis:
                    start, end = bounds([r[fields.index(axis)] for r in items], axis)
        elif p.suffix == ".csv":
            try:
                t = pd.read_csv(p)
                rows = len(t)
                axis = next((c for c in DATES if c in t), "")
                if axis:
                    start, end = bounds(t[axis], axis)
            except pd.errors.EmptyDataError:
                rows = 0
        return dict(
            path=os.path.relpath(p, ROOT),
            rows=rows,
            date_axis=axis,
            start=start,
            end=end,
            bytes=p.stat().st_size,
            sha256=sha,
            lfs_oid=oids.get(p, ""),
            parent_hash_verified=p in expected,
            status="materialized",
        )

    with ThreadPoolExecutor(6) as ex:
        result = list(ex.map(inspect, sorted(paths)))
    result.extend(
        [
            dict(
                path="historical_effective_adjustment_weight_vectors",
                status="partial_missing_see_F0_data/panel_days.csv",
            ),
            dict(
                path="historical_publication_timestamp_weight_anchors",
                status="unattested_by_archived_receipts",
            ),
        ]
    )
    save(pd.DataFrame(result), "F0_data/source_inventory.csv")


if __name__ == "__main__":
    inventory()

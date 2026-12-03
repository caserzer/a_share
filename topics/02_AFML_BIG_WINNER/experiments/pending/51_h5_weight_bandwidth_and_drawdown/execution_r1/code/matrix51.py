"""Build the nominal register, keeping identical-ledger references separate from registered aliases."""

import multiprocessing as mp
from time import sleep
from statistics51 import *


def one(key):
    return {"measured_key": key, **measures(key)}


def run():
    # New chunks survive worker interruption and only contain immutable completed books.
    dest = OUT / "metric_parts"
    dest.mkdir(exist_ok=True)
    done = set()
    for f in dest.glob("*.parquet"):
        done.update(pd.read_parquet(f, columns=["measured_key"]).measured_key)
    arms = list(band.grid())
    canonical = {gridkey(a.canonical()) for a in arms}
    with mp.get_context("fork").Pool(5) as pool:
        while True:
            receipts = {
                key: OUT / key / "receipt.json"
                for key in canonical
                if (OUT / key / "receipt.json").exists()
            }
            direct = [
                key
                for key in sorted(receipts)
                if (OUT / key / "daily.parquet").exists() and key not in done
            ]
            for i in range(0, len(direct), 100):
                chunk = list(pool.imap_unordered(one, direct[i : i + 100]))
                target = dest / f"part_{len(done):05d}.parquet"
                temp = target.with_suffix(".tmp")
                pd.DataFrame(chunk).to_parquet(temp, index=False)
                os.replace(temp, target)
                done.update(k["measured_key"] for k in chunk)
            if len(receipts) == len(canonical):
                break
            if (OUT / "binding_failures.json").exists():
                raise RuntimeError("Inspect missing keys against binding_failures.json")
            sleep(10)
    values = pd.concat([pd.read_parquet(f) for f in sorted(dest.glob("*.parquet"))])
    info = {}
    for key, file in receipts.items():
        r = json.loads(file.read_text())
        info[key] = dict(
            measured_key=r.get("ledger_source", key),
            proof=r.get("identical_ledger_proof", "full_account_replay"),
            receipt_sha256=digest(file),
            **{k + "_error": v for k, v in r["audit"].items()},
        )
    register = pd.DataFrame(
        [
            dict(
                **a._asdict(),
                key=gridkey(a.canonical()),
                registered_alias=a != a.canonical(),
                **info[gridkey(a.canonical())],
            )
            for a in arms
        ]
    )
    assert len(register) == 10506 and register.key.nunique() == 10202
    register.to_parquet(OUT / "run_register.parquet", index=False)
    register.drop_duplicates("key")[
        [
            "key",
            "measured_key",
            *[
                k + "_error"
                for k in ["shares", "cash", "claims", "stock", "fees", "nav"]
            ],
        ]
    ].to_parquet(OUT / "accounting_audit.parquet", index=False)
    result = register.merge(values, on="measured_key", validate="many_to_one")
    assert len(result) == 10506
    result.to_parquet(OUT / "grid_metrics.parquet", index=False, compression="zstd")
    result.to_csv(
        OUT / "grid_metrics.csv.gz",
        index=False,
        compression={"method": "gzip", "mtime": 0},
    )
    print(len(result), len(canonical), len(values), flush=True)


if __name__ == "__main__":
    run()

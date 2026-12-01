from base import *
import gzip, hashlib, json, requests, fitz, re
from concurrent.futures import ThreadPoolExecutor
from original_cells import NUM, UNITS, FIELDS


def build_jobs():
    folders = [
        RESULT / "disclosures/financial",
        OUT / "D5/version_pdfs",
        E43 / "outputs/fundamental/primary_cells",
    ]
    d = pd.read_parquet(OUT / "D5/filing_versions.parquet")
    eligible = pd.read_parquet(OUT / "D5/eligible.parquet")
    ids = set()
    needed = []
    for sym, sub in eligible.groupby("instrument"):
        g = d[d.instrument == sym].sort_values(["published", "quarter", "id"])
        for t in sub.signal_date:
            known = g[g.published < t]
            if known.empty:
                continue
            q = pd.Period(known.quarter.max())
            qs = set([q, q - 4])
            if q.quarter != 4:
                qs.add(pd.Period(f"{q.year - 1}Q4"))
            for k in qs:
                obs = known[known.quarter == str(k)]
                sel = obs[obs.published == obs.published.max()] if len(obs) else obs
                ids.update(sel.id)
                needed.append((sym, t, str(q), str(k), " ".join(sel.id)))
    save(
        "D5/required_versions.parquet",
        pd.DataFrame(
            needed, columns="instrument date current required versions".split()
        ),
    )
    jobs = d[d.id.isin(ids)].copy()
    store = OUT / "D5/report_pdfs"
    store.mkdir(exist_ok=True)

    def get(r):
        loc = next(
            (p / (r.id + ".pdf") for p in folders if (p / (r.id + ".pdf")).exists()),
            store / (r.id + ".pdf"),
        )
        try:
            if not loc.exists():
                res = requests.get(r.url, timeout=(7, 45))
                res.raise_for_status()
                if not res.content.startswith(b"%PDF"):
                    raise ValueError("non PDF original")
                loc.write_bytes(res.content)
            blob = loc.read_bytes()
            with fitz.open(stream=blob, filetype="pdf") as doc:
                pages = len(doc)
            return (
                r.id,
                str(loc.relative_to(ROOT) if loc.is_relative_to(ROOT) else loc),
                pages,
                len(blob),
                hashlib.sha256(blob).hexdigest(),
                "",
            )
        except Exception as e:
            return (r.id, None, 0, 0, None, str(e))

    with ThreadPoolExecutor(6) as ex:
        rows = list(ex.map(get, jobs.itertuples()))
    save(
        "D5/required_pdfs.parquet",
        jobs.merge(
            pd.DataFrame(rows, columns="id path pages bytes hash error".split()),
            validate="1:1",
        ),
    )
    print("required originals", len(rows), sum(bool(r[4]) for r in rows))


if __name__ == "__main__":
    build_jobs()

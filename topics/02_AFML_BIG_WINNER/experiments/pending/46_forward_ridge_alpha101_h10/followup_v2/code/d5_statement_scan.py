from base import *
import gzip, json, re, hashlib, subprocess
import multiprocessing, fitz
from types import SimpleNamespace
from original_cells import UNITS, FIELDS, NUM


def run():
    global scan_document
    root = E43 / "outputs/fundamental"
    d = pd.read_parquet(OUT / "D5/required_pdfs.parquet")
    labels = {
        k: FIELDS[k]
        for k in ["n_income_attr_p", "n_cashflow_act", "total_hldr_eqy_exc_min_int"]
    }
    labels["total_assets"] = r"(资产总计|资产总额|总资产)"
    vals = pd.read_parquet(root / "versions.parquet")
    ids = set(d.instrument)
    assets = []
    for f in (E45 / "followup_r2/sources/raw").glob("balancesheet_vip-*.gz"):
        raw = json.loads(gzip.decompress(f.read_bytes()))["data"]
        g = pd.DataFrame(raw["items"], columns=raw["fields"])
        if "total_assets" in g and len(g):
            assets.append(g)
    aa = pd.concat(assets, ignore_index=True)
    aa = aa[aa.report_type.astype(str).eq("1")].copy()
    aa["date"] = pd.to_datetime(
        aa[["ann_date", "f_ann_date"]].fillna("").max(axis=1), errors="coerce"
    )
    cols = ["ts_code", "date", "end_date"]
    v = pd.concat(
        [vals[cols + list(labels)[:3]], aa[cols + ["total_assets"]]], ignore_index=True
    )
    v["instrument"] = v.ts_code.str[-2:] + v.ts_code.str[:6]
    v["quarter"] = pd.to_datetime(v.end_date).dt.to_period("Q").astype(str)
    refs = {
        (sym, q): g
        for (sym, q), g in v[v.instrument.isin(ids)].groupby(["instrument", "quarter"])
    }
    close = pd.read_parquet(book43.PRIVATE / "close.parquet")
    cap = {}
    for sym in ids:
        file = E43 / f"outputs/sources/cap_{sym}.parquet"
        if file.exists():
            z = pd.read_parquet(file)
            cap[sym] = pd.Series(
                z.total_mv.to_numpy() * 10000, index=pd.to_datetime(z.trade_date)
            ).sort_index()

    def worker(r):
        if not r.hash:
            return []
        f = Path(r.path)
        f = f if f.is_absolute() else ROOT / f
        with f.open("rb") as s:
            assert hashlib.file_digest(s, "sha256").hexdigest() == r.hash
        g = refs.get((r.instrument, r.quarter))
        expected = {}
        if g is not None:
            g = g[g.date <= r.published]
            expected = {k: g[k].dropna().unique() for k in labels}
        end = pd.Period(r.quarter).end_time
        raw = close[r.instrument].loc[:end].dropna()
        shares = np.nan
        if len(raw) and r.instrument in cap:
            shares = cap[r.instrument].get(raw.index[-1], np.nan) / raw.iloc[-1]
        doc = fitz.open(f)
        got = {}
        scale = set()
        for pi, pdfpage in enumerate(doc, 1):
            page = pdfpage.get_text(sort=True)
            compact = re.sub(r"\s", "", page)
            scale.update(x for pat, x in UNITS if re.search(pat, compact))
            for line in page.splitlines():
                if not any(
                    k in line
                    for k in [
                        "净利润",
                        "净额",
                        "股本",
                        "股份总",
                        "股数",
                        "资产",
                        "所有者权益",
                        "股东权益",
                    ]
                ):
                    continue
                hit = NUM.search(line)
                if hit:
                    label = re.sub(r"\s", "", line[: hit.start()])
                    for k, pattern in labels.items():
                        if k in got or not re.search(pattern, label):
                            continue
                        lit = (
                            hit.group()
                            .replace(",", "")
                            .replace("，", "")
                            .replace("−", "-")
                            .replace("(", "-")
                            .replace(")", "")
                        )
                        try:
                            num = float(lit)
                        except ValueError:
                            continue
                        for unit in scale:
                            if any(
                                abs(e - num * unit) <= max(0.015, unit * 0.000001)
                                for e in expected.get(k, [])
                                if abs(e) > 1000
                            ):
                                got[k] = (num * unit, pi, line.strip())
                                break
                if (
                    "shares" not in got
                    and np.isfinite(shares)
                    and re.search(
                        "股份总数|总股本|股份总额|普通股股数|^\s*股本\s+", line
                    )
                ):
                    for token in re.findall(r"[\d,，]+(?:\.\d+)?", line):
                        try:
                            val = float(token.replace(",", "").replace("，", ""))
                        except ValueError:
                            continue
                        for u in (1, 1000, 10000, 1e6):
                            if abs(val * u - shares) < 2:
                                got["shares"] = (val * u, pi, line.strip())
                                break
            if len(got) == 5:
                break
        doc.close()
        return [
            (r.instrument, r.quarter, r.id, r.published, r.hash, field, *values)
            for field, values in got.items()
        ]

    scan_document = worker
    with multiprocessing.get_context("fork").Pool(12) as pool:
        rows = [
            r
            for batch in pool.imap_unordered(
                scan_wrapper, d.to_dict("records"), chunksize=1
            )
            for r in batch
        ]
    facts = pd.DataFrame(
        rows,
        columns="instrument quarter id published hash field value page line".split(),
    )
    save("D5/required_statement_cells.parquet", facts)
    wide = facts.pivot(index="id", columns="field", values="value")
    elig = pd.read_parquet(OUT / "D5/eligible.parquet")
    inputs = pd.read_parquet(
        E45 / "followup_r2/results/defensive_inputs.parquet",
        columns=["signal_date", "instrument", "lowvol", "industry", "cap"],
    )
    elig = elig.merge(inputs, on=["signal_date", "instrument"], validate="1:1")
    needed = pd.read_parquet(OUT / "D5/required_versions.parquet")
    est = []
    for (sym, t), sub in needed.groupby(["instrument", "date"]):
        q = pd.Period(sub.current.iloc[0])
        by = {}
        for r in sub.itertuples():
            docs = r.versions.split()
            z = wide.reindex(docs)
            by[r.required] = (
                z.iloc[0].where(z.notna().all() & z.nunique().eq(1))
                if len(z)
                else pd.Series(dtype=float)
            )
        row = by.get(str(q), pd.Series(dtype=float))
        year = by.get(f"{q.year - 1}Q4", pd.Series(dtype=float))
        prev = by.get(str(q - 4), pd.Series(dtype=float))

        def trailing(col):
            return (
                row.get(col, np.nan)
                if q.quarter == 4
                else row.get(col, np.nan)
                + year.get(col, np.nan)
                - prev.get(col, np.nan)
            )

        earn = trailing("n_income_attr_p")
        cf = trailing("n_cashflow_act")
        avgeq = (
            row.get("total_hldr_eqy_exc_min_int", np.nan)
            + prev.get("total_hldr_eqy_exc_min_int", np.nan)
        ) / 2
        avgassets = (
            row.get("total_assets", np.nan) + prev.get("total_assets", np.nan)
        ) / 2
        est.append(
            (
                sym,
                t,
                str(q),
                earn,
                earn / avgeq if avgeq > 0 else np.nan,
                cf / avgassets if avgassets > 0 else np.nan,
                row.get("shares", np.nan),
            )
        )
    cells = pd.DataFrame(
        est,
        columns="instrument signal_date period earnings roe cfo_assets reported_shares".split(),
    )
    g = elig.merge(cells, how="left", validate="1:1")
    raw = close.to_numpy()[
        close.index.get_indexer(g.signal_date), close.columns.get_indexer(g.instrument)
    ]
    g["checked_cap"] = (g.reported_shares * raw).where(
        abs(g.reported_shares * raw - g.cap) <= np.maximum(2.0, 2 * raw)
    )
    g["EP"] = g.earnings / g.checked_cap
    g["quality"] = np.where(g.industry.isin(["银行", "非银金融"]), g.roe, g.cfo_assets)
    g.loc[g.industry.isin(["未知", "冲突"]), "quality"] = np.nan
    g["financial_possible"] = g[["lowvol", "EP", "quality"]].notna().all(axis=1)
    save("D5/statement_trial.parquet", g)
    print(len(d), len(facts), g.financial_possible.sum(), len(g))


def scan_wrapper(record):
    return scan_document(SimpleNamespace(**record))


if __name__ == "__main__":
    run()

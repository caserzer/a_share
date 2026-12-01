from base import *
from original_cells import NUM, UNITS, FIELDS
import fitz, json, hashlib, re


def run():
    root = E43 / "outputs/fundamental"
    catalog = pd.read_parquet(OUT / "D5/filing_versions.parquet")
    tests = pd.read_parquet(OUT / "D5/pdf_test.parquet")
    eligible = pd.read_parquet(OUT / "D5/eligible.parquet")
    versions = pd.read_parquet(root / "versions.parquet")
    versions["quarter"] = (
        pd.to_datetime(versions.end_date).dt.to_period("Q").astype(str)
    )
    versions["instrument"] = versions.ts_code.str[-2:] + versions.ts_code.str[:6]
    original = []
    for f in (root / "primary_cells").glob("*.json"):
        r = json.loads(f.read_text())
        if r["status"] != "parsed":
            continue
        j = r["code"]
        sym = ("SH" if j.startswith("6") else "SZ") + j
        if sym not in set(eligible.instrument):
            continue
        for c in r["cells"]:
            original.append(
                (
                    sym,
                    r["quarter"],
                    pd.Timestamp(r["date"]),
                    r["id"],
                    r.get("sha256"),
                    c["field"],
                    c["value"],
                    c["page"],
                    c["line"],
                )
            )
    cols = ["n_income_attr_p", "n_cashflow_act", "total_hldr_eqy_exc_min_int"]
    for r in tests[tests.hash.notna()].itertuples():
        paths = [
            OUT / "D5/version_pdfs",
            root / "primary_cells",
            RESULT / "disclosures/financial",
        ]
        f = next(p / (r.id + ".pdf") for p in paths if (p / (r.id + ".pdf")).exists())
        assert hashlib.sha256(f.read_bytes()).hexdigest() == r.hash
        v = versions[
            (versions.instrument == r.instrument)
            & (versions.quarter == r.quarter)
            & (versions.date <= r.published)
        ]
        refs = {col: set(v[col].dropna()) for col in cols}
        seen = set()
        scales = set()
        with fitz.open(f) as doc:
            for i, page in enumerate(doc, 1):
                txt = page.get_text(sort=True)
                compact = re.sub(r"\s", "", txt)
                scales.update(scale for pat, scale in UNITS if re.search(pat, compact))
                for line in txt.splitlines():
                    hit = NUM.search(line)
                    if not hit:
                        continue
                    label = re.sub(r"\s", "", line[: hit.start()])
                    for col in cols:
                        if col in seen or not re.search(FIELDS[col], label):
                            continue
                        token = (
                            hit.group()
                            .replace(",", "")
                            .replace("，", "")
                            .replace("−", "-")
                        )
                        try:
                            value = (
                                float(token)
                                if "(" not in token
                                else -float(token.strip("()"))
                            )
                        except ValueError:
                            continue
                        for scale in scales:
                            if any(
                                abs(x - value * scale) <= max(0.015, scale * 0.000001)
                                for x in refs[col]
                                if abs(x) > 1000
                            ):
                                original.append(
                                    (
                                        r.instrument,
                                        r.quarter,
                                        r.published,
                                        r.id,
                                        r.hash,
                                        col,
                                        value * scale,
                                        i,
                                        line,
                                    )
                                )
                                seen.add(col)
                                break
                if len(seen) == len(cols):
                    break
    cells = pd.DataFrame(
        original,
        columns="instrument quarter pub id sha256 field value page line".split(),
    ).drop_duplicates()
    save("D5/verified_cells.parquet", cells)
    strict = pd.read_parquet(
        root / "strict/panel.parquet",
        columns=["instrument", "signal_date", "checked_cap"],
    )
    g = eligible.merge(strict, how="left", validate="1:1").copy()
    income = cells[cells.field == "n_income_attr_p"]
    missing = pd.read_csv(OUT / "D5/unresolved_first_after_search.csv")
    groups = {sym: grp.sort_values("pub") for sym, grp in income.groupby("instrument")}
    ttm = []
    for sym, grp in g.groupby("instrument"):
        fin = groups.get(sym, pd.DataFrame(columns=income.columns))
        gov = catalog[catalog.instrument == sym]
        absent = set(missing.loc[missing.instrument == sym, "quarter"])
        for row in grp.itertuples():
            visible = gov[gov.published < row.signal_date]
            if visible.empty:
                continue
            last = visible.quarter.max()
            q = pd.Period(last)
            req = (
                [last]
                if q.quarter == 4
                else [last, str(pd.Period(f"{q.year - 1}Q4")), str(q - 4)]
            )
            if any(c in absent for c in req):
                continue
            vals = []
            for quarter in req:
                v = visible[visible.quarter == quarter]
                if v.empty:
                    break
                recent = v[v.published == v.published.max()]
                vv = fin[fin.id.isin(recent.id)].value.unique()
                if len(vv) != 1:
                    break
                vals.append(vv[0])
            if len(vals) == len(req):
                ttm.append(
                    (
                        sym,
                        row.signal_date,
                        last,
                        vals[0] if len(vals) == 1 else vals[0] + vals[1] - vals[2],
                    )
                )
    tx = pd.DataFrame(
        ttm, columns=["instrument", "signal_date", "period", "documented_ttm"]
    )
    g = g.merge(tx, how="left", validate="1:1")
    # Exercise the previously harvested dividend source independently from report retrieval.
    raw = pd.read_parquet(OUT / "sources/dividend.parquet")
    raw = raw[
        raw.div_proc.eq("实施") & raw.ex_date.notna() & raw.cash_div_tax.gt(0)
    ].copy()
    raw["ex"] = pd.to_datetime(raw.ex_date)
    cat = pd.read_parquet(RESULT / "disclosures/catalog/originals.parquet")
    new = []
    for sym, sub in g.groupby("instrument"):
        events = raw[raw.instrument == sym][
            ["end_date", "ex", "cash_div_tax"]
        ].drop_duplicates()
        docs = cat[(cat.instrument == sym) & cat.sha256.notna()].copy()
        docs["pub"] = pd.to_datetime(docs.announcement)
        for d in sub.signal_date:
            relevant = events[
                (events.ex <= d) & (events.ex > d - pd.DateOffset(years=1))
            ]
            flags = [
                bool(((docs.pub < e) & (docs.pub >= e - pd.Timedelta(days=30))).any())
                for e in relevant.ex
            ]
            new.append((sym, d, len(relevant), sum(flags), relevant.cash_div_tax.sum()))
    records = pd.DataFrame(
        new,
        columns=[
            "instrument",
            "signal_date",
            "cash_events_12m",
            "events_with_candidate_original",
            "vendor_cash_ps_12m",
        ],
    )
    g = g.merge(records, validate="1:1")
    g["documented_EP"] = g.documented_ttm / g.checked_cap
    save("D5/anchor_trial.parquet", g)
    print(len(cells), len(tx), g.documented_EP.notna().sum())


if __name__ == "__main__":
    run()

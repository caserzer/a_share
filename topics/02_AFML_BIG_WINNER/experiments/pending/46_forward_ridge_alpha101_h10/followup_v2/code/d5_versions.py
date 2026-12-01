from base import *
import gzip, json, re, hashlib, requests
from concurrent.futures import ThreadPoolExecutor
import fitz


def main():
    base = OUT / "D5"
    orig = RESULT / "disclosures/financial"
    notices = {}
    for rec in json.loads((base / "source/receipts.json").read_text()):
        for h in rec["pages"]:
            file = (orig if rec.get("reused") else base / "source") / (h + ".json.gz")
            blob = gzip.decompress(file.read_bytes())
            assert hashlib.sha256(blob).hexdigest() == h
            for r in json.loads(blob)["announcements"]:
                notices[str(r["announcementId"])] = r
    alternate = base / "alternate_index.csv"
    if alternate.exists():
        chosen = set(
            pd.read_csv(alternate, dtype={"candidate_ids": str}).candidate_ids.dropna()
        )
        for f in (base / "alternate_index").glob("*.json.gz"):
            for r in (
                json.loads(gzip.decompress(f.read_bytes())).get("announcements") or []
            ):
                if str(r["announcementId"]) in chosen:
                    notices[str(r["announcementId"])] = r
    rows = []
    for ident, r in notices.items():
        t = re.sub("<.*?>", "", r["announcementTitle"])
        if re.search("摘要|英文|英语|关于|审计报告|董事会|提示性|公告|正文", t):
            continue
        yr = re.search(r"(20\d\d)\s*年", t)
        if not yr:
            continue
        q = (
            3
            if "三季" in t
            else 1
            if "一季" in t
            else 2
            if re.search("半年|中期", t)
            else 4
            if "年度报告" in t
            else 0
        )
        if not q:
            continue
        pub = (
            pd.Timestamp(r["announcementTime"], unit="ms", tz="UTC")
            .tz_convert("Asia/Shanghai")
            .tz_localize(None)
            .normalize()
        )
        code = r["secCode"]
        sym = ("SH" if code.startswith("6") else "SZ") + code
        rows.append(
            (
                sym,
                yr[1] + "Q" + str(q),
                pub,
                ident,
                t,
                "https://static.cninfo.com.cn/" + r["adjunctUrl"],
                bool(re.search("更正|修订|修正|更新|重述|调整后", t)),
            )
        )
    d = pd.DataFrame(
        rows, columns="instrument quarter published id title url corrected".split()
    ).sort_values(["instrument", "quarter", "published", "id"])
    d = d[
        (d.quarter >= "2019Q1")
        & (d.quarter <= "2022Q3")
        & (d.published <= "2022-12-31")
    ]
    save("D5/filing_versions.parquet", d)
    missing = d.groupby(["instrument", "quarter"]).filter(lambda x: x.corrected.all())
    if not alternate.exists():
        save("D5/missing_first_versions.csv", missing)
    save("D5/unresolved_first_after_search.csv", missing)
    prior = pd.read_csv(
        E43 / "outputs/fundamental/strict/revision_exclusions.csv", dtype={"code": str}
    )
    prior["instrument"] = (
        np.where(prior.code.str.startswith("6"), "SH", "SZ") + prior.code
    )
    eligible = pd.read_parquet(base / "eligible.parquet")
    prior = prior[
        prior.instrument.isin(eligible.instrument)
        & (prior.start <= "2022-12-31")
        & (prior.end >= "2022-01-01")
    ].copy()

    def title(s):
        return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", s).lower()

    prior["same_title_date"] = prior.apply(
        lambda r: any(
            title(t) in title(r.title) or title(r.title) in title(t)
            for t in d[(d.instrument == r.instrument) & (d.published == r.start)].title
        ),
        axis=1,
    )
    save("D5/independent_corrections.csv", prior)
    # Test PDF retrieval on every revised-only case and on the first/corrected pair for each affected issuer.
    pair = d.groupby(["instrument", "quarter"]).filter(lambda g: g.corrected.any())
    source = base / "version_pdfs"
    source.mkdir(exist_ok=True)

    def fetch(r):
        f = source / (r.id + ".pdf")
        existing = [
            f,
            E43 / "outputs/fundamental/primary_cells" / (r.id + ".pdf"),
            orig / (r.id + ".pdf"),
        ]
        try:
            p = next((p for p in existing if p.exists()), f)
            if not p.exists():
                res = requests.get(r.url, timeout=(6, 35))
                res.raise_for_status()
                if not res.content.startswith(b"%PDF"):
                    raise ValueError("not a PDF")
                f.write_bytes(res.content)
            blob = p.read_bytes()
            with fitz.open(stream=blob, filetype="pdf") as doc:
                pg = len(doc)
                first = doc[0].get_text()[:240]
            return (
                r.instrument,
                r.quarter,
                r.id,
                r.published,
                r.corrected,
                r.url,
                pg,
                hashlib.sha256(blob).hexdigest(),
                first,
                "",
            )
        except Exception as e:
            return (
                r.instrument,
                r.quarter,
                r.id,
                r.published,
                r.corrected,
                r.url,
                0,
                None,
                "",
                str(e),
            )

    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(fetch, pair.itertuples()))
    receipt = pd.DataFrame(
        rows,
        columns="instrument quarter id published corrected url pages hash first_page error".split(),
    )
    save("D5/pdf_test.parquet", receipt)
    byday = eligible[["instrument", "signal_date"]].copy()
    byday["missing_first"] = False
    byday["out_of_catalogue_correction"] = False
    for r in missing.itertuples():
        byday.loc[
            (byday.instrument == r.instrument) & (byday.signal_date >= r.published),
            "missing_first",
        ] = True
    for r in prior[~prior.same_title_date].itertuples():
        byday.loc[
            (byday.instrument == r.instrument)
            & (byday.signal_date >= r.start)
            & (byday.signal_date <= r.end),
            "out_of_catalogue_correction",
        ] = True
    save("D5/version_flags.parquet", byday)
    print(
        "documents",
        len(d),
        "corrected-only",
        len(missing),
        "unresolved independent notices",
        sum(~prior.same_title_date),
        "PDF tests",
        len(receipt),
    )


if __name__ == "__main__":
    main()

"""Verify gross dividends, share bases and effective dates against implementation notices."""

from base import *
import gzip, hashlib, json, re, requests, subprocess
import fitz
from concurrent.futures import ThreadPoolExecutor


def run():
    dest = OUT / "D5/dividend_documents"
    dest.mkdir(exist_ok=True)
    source = RESULT / "disclosures/catalog"
    catalog = pd.read_parquet(source / "originals.parquet")
    sample = pd.read_parquet(OUT / "D5/eligible.parquet")
    master = json.loads(
        (E43 / "outputs/fundamental/originals/directory.json").read_text()
    )["stockList"]
    org = {x["code"]: x["orgId"] for x in master}
    vendor = []
    for path in (E45 / "followup_r2/sources/raw").glob("dividend-*.gz"):
        d = json.loads(gzip.decompress(path.read_bytes()))["data"]
        vendor.append(pd.DataFrame(d["items"], columns=d["fields"]))
    events = pd.concat(vendor, ignore_index=True)
    events["instrument"] = events.ts_code.str[-2:] + events.ts_code.str[:6]
    events = events[
        events.instrument.isin(sample.instrument)
        & events.div_proc.eq("实施")
        & events.cash_div_tax.gt(0)
    ].copy()
    events["ex"] = pd.to_datetime(events.ex_date)
    events = events[events.ex.between("2021-01-01", "2022-12-31")].drop_duplicates(
        ["instrument", "ex", "cash_div_tax", "base_share"]
    )

    def issuer(sym):
        code = sym[2:]
        rows = {}
        base = catalog[(catalog.instrument == sym) & (catalog.announcement < "2023")]
        for r in base.itertuples():
            if pd.notna(r.sha256):
                f = source / r.path
                assert hashlib.sha256(f.read_bytes()).hexdigest() == r.sha256
                rows[str(r.announcement), r.url] = (
                    sym,
                    pd.Timestamp(r.announcement),
                    r.title,
                    r.url,
                    str(f),
                    r.sha256,
                    "",
                )
        if not sym.startswith("SH") and len(rows):
            return list(rows.values())
        for term in ["权益分派实施", "分红派息实施"]:
            try:
                f = dest / (sym + "_" + term + ".json.gz")
                if f.exists():
                    b = json.loads(gzip.decompress(f.read_bytes()))
                else:
                    params = dict(
                        pageSize=30,
                        pageNum=1,
                        tabName="fulltext",
                        column="szse",
                        stock=code + "," + org[code],
                        searchkey=term,
                        seDate="2021-01-01~2022-12-31",
                        sortName="time",
                        sortType="asc",
                        isHLtitle="true",
                    )
                    resp = requests.post(
                        "https://www.cninfo.com.cn/new/hisAnnouncement/query",
                        data=params,
                        headers={
                            "Referer": "https://www.cninfo.com.cn/",
                            "User-Agent": "Mozilla/5.0",
                        },
                        timeout=(7, 25),
                    )
                    resp.raise_for_status()
                    b = resp.json()
                    assert b["totalAnnouncement"] <= 30
                    f.write_bytes(gzip.compress(resp.content, mtime=0))
                for x in b.get("announcements") or []:
                    assert x["secCode"] == code
                    title = re.sub("<.*?>", "", x["announcementTitle"])
                    if "实施" not in title or re.search(
                        "英文|关于|提示|调整|更正|B股", title
                    ):
                        continue
                    url = "https://static.cninfo.com.cn/" + x["adjunctUrl"]
                    p = dest / (str(x["announcementId"]) + ".pdf")
                    pub = (
                        pd.Timestamp(x["announcementTime"], unit="ms", tz="UTC")
                        .tz_convert("Asia/Shanghai")
                        .tz_localize(None)
                        .normalize()
                    )
                    if not p.exists():
                        rs = requests.get(url, timeout=(7, 25))
                        rs.raise_for_status()
                        if not rs.content.startswith(b"%PDF"):
                            raise ValueError("non PDF dividend")
                        p.write_bytes(rs.content)
                    rows[str(pub), url] = (
                        sym,
                        pub,
                        title,
                        url,
                        str(p),
                        hashlib.sha256(p.read_bytes()).hexdigest(),
                        "",
                    )
            except Exception as err:
                rows[term, "error"] = (sym, pd.NaT, term, "", "", "", str(err))
        return list(rows.values())

    with ThreadPoolExecutor(5) as pool:
        docs = [
            r
            for chunk in pool.map(issuer, sorted(events.instrument.unique()))
            for r in chunk
        ]
    df = pd.DataFrame(
        docs, columns="instrument published title url path hash error".split()
    )
    save("D5/dividend_sources.parquet", df)
    verified = []
    cache = {}

    def numbers(s):
        return [
            float(n.replace(",", ""))
            for n in re.findall(r"(?<![\d.])\d[\d,]*(?:\.\d+)?", s)
        ]

    for e in events.itertuples():
        candidates = df[
            (df.instrument == e.instrument)
            & (df.published < e.ex)
            & (df.published >= e.ex - pd.Timedelta(days=35))
        ]
        cert = False
        matched = None
        for doc in candidates.itertuples():
            if doc.path not in cache:
                with fitz.open(doc.path) as notice:
                    cache[doc.path] = re.sub(
                        r"\s", "", "".join(p.get_text(sort=True) for p in notice)
                    ).replace("，", ",")
            txt = cache[doc.path]
            dd = e.ex
            dates = [
                f"{dd.year}年{dd.month}月{dd.day}日",
                dd.strftime("%Y/%m/%d"),
                dd.strftime("%Y-%m-%d"),
                f"{dd.year}/{dd.month}/{dd.day}",
            ]
            day = any(x in txt for x in dates)
            amounts = [
                (float(m[1]), float(m[2]))
                for m in re.finditer(
                    r"每(10|1)?股(?:[股派发放现金红利人民币含税（）():：为共计派息]{0,24})(\d+(?:\.\d+)?)元",
                    txt,
                )
                if m[1]
            ]
            # '每股现金红利0.123元' denom one is implicit.
            amounts.extend(
                (1.0, float(m[1]))
                for m in re.finditer(
                    r"每股[股派发放现金红利人民币含税（）():：为共计派息]{0,24}(\d+(?:\.\d+)?)元",
                    txt,
                )
            )
            ok_cash = any(abs(b / a - e.cash_div_tax) < 1e-8 for a, b in amounts)
            count = e.base_share * 10000 if pd.notna(e.base_share) else np.nan
            expected_gross = count * e.cash_div_tax
            ok_base = (
                any(abs(v - count) <= 1 for v in numbers(txt))
                if np.isfinite(count)
                else False
            )
            ok_total = (
                any(abs(v - expected_gross) <= 1 for v in numbers(txt))
                if np.isfinite(expected_gross)
                else False
            )
            if day and ok_cash and (ok_base or ok_total):
                matched = (doc.hash, doc.path, ok_base, ok_total)
                cert = True
                break
        verified.append(
            (
                e.instrument,
                dd,
                e.cash_div_tax,
                e.base_share,
                len(candidates),
                cert,
                *(matched or (None, None, False, False)),
            )
        )
    ev = pd.DataFrame(
        verified,
        columns="instrument ex gross_ps base_10k candidates verified hash path printed_base printed_total".split(),
    )
    save("D5/dividend_events.parquet", ev)
    rows = []
    for sym, items in sample.groupby("instrument"):
        es = ev[ev.instrument == sym]
        for day in items.signal_date:
            s = es[(es.ex <= day) & (es.ex > day - pd.DateOffset(years=1))]
            known = len(s) > 0 and s.verified.all()
            rows.append(
                (
                    sym,
                    day,
                    len(s),
                    s.verified.sum(),
                    known,
                    (s.gross_ps * s.base_10k * 10000).sum() if known else np.nan,
                )
            )
    save(
        "D5/dividend_trial.parquet",
        pd.DataFrame(
            rows,
            columns="instrument signal_date events_12m verified_events all_known documented_cash_12m".split(),
        ),
    )


if __name__ == "__main__":
    run()

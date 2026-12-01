from base import *
import requests, json, hashlib, gzip, re
from concurrent.futures import ThreadPoolExecutor


def main():
    s = OUT / "D5"
    missing = pd.read_csv(s / "missing_first_versions.csv")
    directory = json.loads(
        (E43 / "outputs/fundamental/originals/directory.json").read_text()
    )["stockList"]
    org = {v["code"]: v["orgId"] for v in directory}
    dest = s / "alternate_index"
    dest.mkdir(exist_ok=True)

    def probe(r):
        sym = r.instrument
        code = sym[2:]
        q = pd.Period(r.quarter, freq="Q")
        prefix = f"{q.year}年"
        terms = ["第一季度报告", "半年度报告", "第三季度报告", "年度报告"]
        key = prefix + terms[q.quarter - 1]
        records = {}
        params = dict(
            pageSize=30,
            tabName="fulltext",
            column="szse",
            stock=code
            + ","
            + org.get(code, ("gssh0" if sym.startswith("SH") else "gssz0") + code),
            searchkey=key,
            seDate=f"{q.end_time.date()}~2022-12-31",
            sortName="time",
            sortType="asc",
            isHLtitle="true",
        )
        try:
            for n in range(1, 51):
                f = dest / (sym + "_" + str(q) + "_" + str(n) + ".json.gz")
                if f.exists():
                    b = json.loads(gzip.decompress(f.read_bytes()))
                else:
                    response = requests.post(
                        "https://www.cninfo.com.cn/new/hisAnnouncement/query",
                        data=dict(**params, pageNum=n),
                        headers={
                            "Referer": "https://www.cninfo.com.cn/",
                            "User-Agent": "Mozilla/5.0",
                        },
                        timeout=(7, 20),
                    )
                    response.raise_for_status()
                    b = response.json()
                    f.write_bytes(gzip.compress(response.content, mtime=0))
                for doc in b.get("announcements") or []:
                    if doc["secCode"] != code:
                        raise ValueError("issuer mismatch")
                    records[str(doc["announcementId"])] = doc
                if len(records) >= b["totalAnnouncement"]:
                    break
            if len(records) != b["totalAnnouncement"]:
                raise ValueError("incomplete index")
            original = []
            for doc in records.values():
                title = re.sub("<.*?>", "", doc["announcementTitle"])
                if key in title and not re.search(
                    "更正|修订|修正|更新|重述|调整后|摘要|英文|关于|公告|正文|说明|审计",
                    title,
                ):
                    original.append(str(doc["announcementId"]))
            return (sym, str(q), len(records), len(original), " ".join(original), "")
        except Exception as exc:
            return (sym, str(q), len(records), None, "", str(exc))

    with ThreadPoolExecutor(3) as ex:
        rows = list(
            ex.map(
                probe, missing.drop_duplicates(["instrument", "quarter"]).itertuples()
            )
        )
    save(
        "D5/alternate_index.csv",
        pd.DataFrame(
            rows,
            columns="instrument quarter notices first_candidates candidate_ids error".split(),
        ),
    )


if __name__ == "__main__":
    main()

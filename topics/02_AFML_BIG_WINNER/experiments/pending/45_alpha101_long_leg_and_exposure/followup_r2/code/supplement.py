from acquire import *
import requests, gzip


def main():
    rows = pd.read_csv(RES / "acquisition.csv")
    specs = []
    for r in rows.query("api=='balancesheet_vip' and rows==2000").itertuples():
        p = json.loads(r.params)
        if p["offset"] == 6000:
            specs.append(
                (
                    r.api,
                    dict(p, offset=8000),
                    "ts_code,end_date,ann_date,f_ann_date,report_type,total_assets",
                )
            )
    with ThreadPoolExecutor(5) as ex:
        results = list(ex.map(request, specs))
    while any(r["rows"] == 2000 for r in results[-len(specs) :]) and specs:
        specs = [
            (
                r["api"],
                dict(r["params"], offset=r["params"]["offset"] + 2000),
                "ts_code,end_date,ann_date,f_ann_date,report_type,total_assets",
            )
            for r in results[-len(specs) :]
            if r["rows"] == 2000
        ]
        with ThreadPoolExecutor(5) as ex:
            results.extend(ex.map(request, specs))
    pd.DataFrame(results).to_json(RES / "assets_pages.json", orient="records")
    urls = {
        "transfer_2017": "https://www.citicf.com/e-futures/attached/file/20190531/1559270351744011050.pdf",
        "transfer_2022": "https://www.citicf.com/zt/2019/service2019/file/银期转账业务指南（2022年3月）.pdf",
        "fees_2019": "https://www.hxqh.com/htmls/notice/20190419/0211ae63c89743c68e53029c98321e2e.html",
        "fees_2023": "https://www.ccbfutures.com/main/a/20230317/60122.shtml",
        "contract": "https://www.cffex.com.cn/hs300/",
    }

    def capture(item):
        name, url = item
        try:
            r = requests.get(url, timeout=12)
            r.raise_for_status()
            dest = (
                FOLLOW
                / "sources"
                / (name + (".pdf" if url.endswith(".pdf") else ".html"))
            )
            dest.write_bytes(r.content)
            return dict(
                name=name,
                url=url,
                hash=hashlib.sha256(r.content).hexdigest(),
                bytes=len(r.content),
            )
        except Exception as exc:
            return dict(name=name, url=url, error=type(exc).__name__)

    with ThreadPoolExecutor(5) as ex:
        pd.DataFrame(ex.map(capture, urls.items())).to_csv(
            RES / "rules_sources.csv", index=False
        )


if __name__ == "__main__":
    main()

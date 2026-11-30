from acquire import *
import requests


def main():
    rows = []
    specs = [
        (
            "index_daily",
            dict(ts_code="H00300.CSI", start_date="20190101", end_date="20210115"),
            "ts_code,trade_date,close",
        )
    ]
    if not (RES / "IF_choices.csv").exists():
        from hedge_inputs import prepare_choices
        prepare_choices(market(False))
    dates = (
        pd.read_csv(RES / "IF_choices.csv")
        .dropna(subset=["missing"])
        .date.str.replace("-", "")
    )
    specs.extend(
        (
            "ft_limit",
            dict(trade_date=t, exchange="CFFEX"),
            "ts_code,trade_date,up_limit,down_limit,m_ratio",
        )
        for t in dates
    )
    with ThreadPoolExecutor(4) as ex:
        rows.extend(ex.map(request, specs))
    urls = {
        "cashclock17": "https://www.citicsf.com/e-futures/attached/file/20190531/1559270351744011050.pdf",
        "cashclock22": "https://www.citicsf.com/zt/2019/service2019/file/银期转账业务指南（2022年3月）.pdf",
        "IF_contract": "https://www.citicsf.com/zt/2020/jr2020/indexQD.html",
        "IF_tick": "https://www.citicsf.com/e-futures/attached/file/20170613/1497336295484008449.pdf",
        "IF_exchange": "http://www.cffex.com.cn/hs300/",
        "limits_202502": "http://www.cffex.com.cn/sj/historysj/202502/zip/202502.zip",
    }

    def get(item):
        name, url = item
        try:
            r = requests.get(url, timeout=12)
            r.raise_for_status()
            f = (
                FOLLOW
                / "sources"
                / (
                    name
                    + (
                        ".pdf"
                        if url.endswith(".pdf")
                        else ".zip"
                        if url.endswith(".zip")
                        else ".html"
                    )
                )
            )
            f.write_bytes(r.content)
            return dict(
                api=name,
                url=url,
                sha256=hashlib.sha256(r.content).hexdigest(),
                bytes=len(r.content),
            )
        except Exception as exc:
            return dict(api=name, url=url, error=type(exc).__name__)

    with ThreadPoolExecutor(6) as ex:
        rows.extend(ex.map(get, urls.items()))
    pd.DataFrame(rows).to_json(
        RES / "sources_supplement.json", orient="records", force_ascii=False
    )


if __name__ == "__main__":
    main()

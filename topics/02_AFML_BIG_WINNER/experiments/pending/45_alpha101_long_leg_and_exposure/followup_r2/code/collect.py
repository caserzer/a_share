from acquire import *
import gzip, time


def main():
    receipts = []

    def collect(spec):
        api, params, fields = spec
        for pause in [0, 5, 65, 65]:
            if pause:
                time.sleep(pause)
            r = request(spec)
            if r["code"] in (0, -2001):
                break
        return r

    basic = next(provider.RAW.glob("fut_basic-*"))
    contracts = provider.get_frame(json.loads(gzip.decompress(basic.read_bytes())))
    contracts = contracts.query(
        "fut_code=='IF' and delist_date>='20210101' and list_date<='20261012'"
    )
    stocks = pd.read_parquet(
        OUT / "scores.parquet", columns=["instrument"]
    ).instrument.unique()
    specs = []
    for ts in contracts.ts_code:
        for api, fields in [
            (
                "fut_daily",
                "ts_code,trade_date,open,high,low,close,settle,pre_settle,vol",
            ),
            (
                "fut_settle",
                "ts_code,trade_date,trading_fee_rate,offset_today_fee,short_margin_rate",
            ),
            ("ft_limit", "ts_code,trade_date,up_limit,down_limit"),
        ]:
            specs.append((api, dict(ts_code=ts), fields))
    for sym in stocks:
        specs.append(
            (
                "dividend",
                dict(ts_code=sym[2:] + "." + sym[:2]),
                "ts_code,end_date,ann_date,div_proc,cash_div_tax,base_share,record_date,ex_date,imp_ann_date",
            )
        )
    for q in pd.period_range("2018Q1", "2026Q3", freq="Q"):
        for offset in (0, 2000, 4000, 6000):
            specs.append(
                (
                    "balancesheet_vip",
                    dict(
                        period=q.end_time.strftime("%Y%m%d"), offset=offset, limit=2000
                    ),
                    "ts_code,end_date,ann_date,f_ann_date,report_type,total_assets",
                )
            )
    with ThreadPoolExecutor(6) as ex:
        for i, r in enumerate(ex.map(collect, specs)):
            receipts.append(r)
            if i % 50 == 0:
                print(i, r["api"], r["code"], flush=True)
    pd.DataFrame(receipts).assign(params=lambda g: g.params.map(json.dumps)).to_csv(
        RES / "acquisition.csv", index=False
    )


if __name__ == "__main__":
    main()

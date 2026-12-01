"""Cache public market data from the project's existing licensed source. Never persist credentials."""

from base import *
import gzip, json, hashlib, requests, time
from datetime import datetime, timezone
from dotenv import dotenv_values

STORE = OUT / "sources"


def query(api, params, key, fields=""):
    dest = STORE / api / (key + ".json.gz")
    if dest.exists():
        return json.loads(gzip.decompress(dest.read_bytes()))
    env = dotenv_values(ROOT.parents[4] / "topics/01_askhare_qlib/.env")
    token = env.get("TUSHARE_TOKEN")
    if not token:
        raise RuntimeError("Existing Tushare credential unavailable")
    r = requests.post(
        "https://api.tushare.pro",
        json=dict(api_name=api, token=token, params=params, fields=fields),
        timeout=(6, 35),
    )
    r.raise_for_status()
    body = r.json()
    if body.get("code") != 0:
        raise ValueError(
            (
                api,
                body["code"],
                str(body.get("msg", "")).replace(token, "[redacted]")[:180],
            )
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    assert token.encode() not in r.content
    dest.write_bytes(gzip.compress(r.content, mtime=0))
    dest.with_suffix(".receipt").write_text(
        json.dumps(
            dict(
                url="https://api.tushare.pro",
                api=api,
                params=params,
                fields=fields,
                sha256=hashlib.sha256(r.content).hexdigest(),
                time=datetime.now(timezone.utc).isoformat(),
            )
        )
    )
    return body


def run(mode):
    from concurrent.futures import ThreadPoolExecutor

    codes = pd.read_parquet(
        RESULT / "scores_h5.parquet", columns=["instrument"]
    ).instrument.unique()
    tasks = [
        ("index_classify", dict(src="SW2014", level="L1"), "SW2014", ""),
        (
            "stock_basic",
            dict(list_status="L"),
            "L",
            "ts_code,market,list_date,delist_date",
        ),
        (
            "stock_basic",
            dict(list_status="D"),
            "D",
            "ts_code,market,list_date,delist_date",
        ),
    ]
    apis = [
        (
            "dividend",
            "ts_code,ann_date,end_date,div_proc,stk_div,stk_bo_rate,stk_co_rate,cash_div,cash_div_tax,record_date,ex_date,pay_date,div_listdate",
        ),
        ("daily", "ts_code,trade_date,open,high,low,close,pre_close,vol,amount"),
        ("adj_factor", "ts_code,trade_date,adj_factor"),
    ]
    for sym in sorted(codes):
        c = sym[2:] + "." + sym[:2]
        for api, fields in apis:
            params = {"ts_code": c}
            if api != "dividend":
                params.update(start_date="20201201", end_date="20261012")
            tasks.append((api, params, sym, fields))
    if mode == "probe":
        tasks = tasks[:6]

    def one(args):
        try:
            return (args[0], args[2], len(query(*args)["data"]["items"]), "")
        except Exception as e:
            return (args[0], args[2], None, str(e))

    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(one, tasks))
    t = pd.DataFrame(rows, columns=["source", "key", "rows", "error"])
    save("sources/" + mode + ".csv", t)
    print(t.groupby("source").rows.count(), t.error.str[:160].value_counts().head())
    return t


if __name__ == "__main__":
    run(sys.argv[1])

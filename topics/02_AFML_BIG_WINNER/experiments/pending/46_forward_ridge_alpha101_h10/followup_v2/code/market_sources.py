from tushare46 import query, STORE
from base import *
import gzip, json, hashlib


def frame(api, code):
    path = STORE / api / (code + ".json.gz")
    data = gzip.decompress(path.read_bytes())
    rec = json.loads(path.with_suffix(".receipt").read_text())
    assert hashlib.sha256(data).hexdigest() == rec["sha256"]
    b = json.loads(data)["data"]
    return pd.DataFrame(b["items"], columns=b["fields"])


def normalize():
    for api in ["daily", "adj_factor", "dividend", "stock_basic"]:
        files = sorted((STORE / api).glob("*.json.gz"))
        g = pd.concat(
            [frame(api, p.name.split(".")[0]) for p in files], ignore_index=True
        )
        g["instrument"] = g.ts_code.str[-2:] + g.ts_code.str[:6]
        if api in ["daily", "adj_factor"]:
            g["date"] = pd.to_datetime(g.trade_date)
            assert not g.duplicated(["instrument", "date"]).any()
        save(f"sources/{api}.parquet", g)


def probe():
    # Fixed pilot date and securities previously registered by EP41, before inspecting returns.
    rec = []
    pilot = pd.read_csv(next(ROOT.parent.glob("41_*/sources/n1/pilot_design.csv")))
    for row in pilot.itertuples():
        sym = row.original
        c = sym[2:] + "." + sym[:2]
        date = row.start
        for api, args in [
            ("stk_auction", dict(ts_code=c, trade_date=date.replace("-", ""))),
            (
                "stk_mins",
                dict(
                    ts_code=c,
                    freq="1min",
                    start_date=date + " 09:00:00",
                    end_date=date + " 09:45:00",
                ),
            ),
        ]:
            key = sym + "_" + date
            try:
                v = query(api, args, key)
                rec.append((api, key, len(v["data"]["items"]), ""))
            except Exception as ex:
                rec.append((api, key, None, str(ex)))
    save(
        "sources/intraday_probe.csv",
        pd.DataFrame(rec, columns=["api", "key", "rows", "error"]),
    )


if __name__ == "__main__":
    normalize() if sys.argv[1] == "normalize" else probe()

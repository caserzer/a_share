"""Use the existing project data provider; keep independent receipts for failed calls."""

from env45 import *
from concurrent.futures import ThreadPoolExecutor
import json

sys.path.insert(0, str(next(BASE.parent.glob("42_*/events"))))
import fetch_sources as provider

provider.RAW = FOLLOW / "sources" / "raw"


def request(spec):
    api, params, fields = spec
    try:
        r = provider.query(api, params, fields)
        return dict(
            api=api,
            params=params,
            code=r["code"],
            message=r["message"],
            rows=len(r["data"].get("items", [])),
            sha256=r["sha256"],
        )
    except Exception as exc:
        return dict(
            api=api,
            params=params,
            code="NO_RESPONSE",
            message=type(exc).__name__,
            rows=0,
        )


if __name__ == "__main__":
    req = [
        (
            "fut_basic",
            dict(exchange="CFFEX", fut_type="1"),
            "ts_code,symbol,fut_code,multiplier,list_date,delist_date,last_ddate",
        ),
        (
            "fut_daily",
            dict(ts_code="IF2409.CFX"),
            "ts_code,trade_date,open,settle,pre_settle,vol,close",
        ),
        (
            "fut_settle",
            dict(ts_code="IF2409.CFX"),
            "ts_code,trade_date,settle,trading_fee,trading_fee_rate,long_margin_rate,short_margin_rate",
        ),
        (
            "dividend",
            dict(ts_code="600000.SH"),
            "ts_code,end_date,ann_date,div_proc,cash_div_tax,base_share,record_date,ex_date,imp_ann_date",
        ),
    ]
    with ThreadPoolExecutor(4) as ex:
        ans = list(ex.map(request, req))
    (RES / "source_probe.json").write_text(
        json.dumps(ans, ensure_ascii=False, indent=2)
    )
    print([(a["api"], a["code"], a["rows"], a["message"][:80]) for a in ans])
    if any(a["code"] == "NO_RESPONSE" for a in ans):
        sys.exit(2)

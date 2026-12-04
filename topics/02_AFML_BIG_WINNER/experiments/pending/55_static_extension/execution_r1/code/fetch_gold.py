"""Archive missing gold ETF observations from the existing project provider."""

import gzip
import json
from pathlib import Path

import requests
from dotenv import dotenv_values

run = Path(__file__).resolve().parents[1]
repo = next(p for p in run.parents if (p / "topics/01_askhare_qlib").is_dir())
symbol = "518880.SH"
for api in ("fund_daily", "fund_adj", "fund_div"):
    dest = run / "inputs" / f"{api}_{symbol}.json.gz"
    if dest.exists():
        continue
    params = {"ts_code": symbol}
    if api != "fund_div":
        params.update(start_date="20261009", end_date="20261204")
    token = dotenv_values(repo / "topics/01_askhare_qlib/.env")["TUSHARE_TOKEN"]
    response = requests.post(
        "https://api.tushare.pro",
        json=dict(api_name=api, token=token, params=params, fields=""),
        timeout=35,
    )
    response.raise_for_status()
    body = response.json()
    assert body["code"] == 0 and body["data"]["fields"]
    assert api == "fund_div" or len(body["data"]["items"]) == 41
    temp = dest.with_suffix(".tmp")
    temp.write_bytes(gzip.compress(response.content, mtime=0))
    temp.replace(dest)
    print(api, len(body["data"]["items"]))

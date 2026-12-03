"""Archive dated spot ETF observations from the project's established data provider."""
import gzip
import hashlib
import json
from pathlib import Path
import time

import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
CODES = ("511010.SH", "518880.SH", "511360.SH")


def main():
    dest = ROOT / "sources" / "etf"
    dest.mkdir(parents=True, exist_ok=True)
    token = dotenv_values(ROOT.parents[3] / "01_askhare_qlib/.env")["TUSHARE_TOKEN"]
    records = []
    for code in CODES:
        for api in ("fund_daily", "fund_adj", "fund_div"):
            params = {"ts_code": code}
            if api != "fund_div":
                params.update(start_date="20210108", end_date="20261012")
            path = dest / f"{code}_{api}.json.gz"
            row = dict(api=api, params=params, endpoint="https://api.tushare.pro")
            if not path.is_file():
                for attempt in range(2):
                    try:
                        result = requests.post(row["endpoint"], json=dict(api_name=api, token=token,
                            params=params, fields=""), timeout=(5, 20))
                        result.raise_for_status()
                        payload = result.json()
                        if payload.get("code") != 0:
                            row["issue"] = f"provider_code_{payload.get('code')}"
                            break
                        path.write_bytes(gzip.compress(result.content, mtime=0))
                        break
                    except (requests.RequestException, ValueError) as exc:
                        row["issue"] = type(exc).__name__
                        if attempt == 0:
                            time.sleep(0.3)
            if path.is_file():
                data = json.loads(gzip.decompress(path.read_bytes()))["data"]
                row.update(rows=len(data["items"]), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                row.pop("issue", None)
            records.append(row)
    (dest / "receipts.json").write_text(json.dumps(records, indent=2) + "\n")
    print([(r["params"]["ts_code"],r["api"],r.get("rows",r.get("issue"))) for r in records])
    if not all("rows" in r for r in records):
        raise SystemExit(2)


if __name__ == "__main__":
    main()

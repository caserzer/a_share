"""Recover the exact three pre-existing EP41 pilot windows for six public symbols."""

from base import *
import hashlib, json, socket, baostock as bs


def run():
    source = next(ROOT.parent.glob("41_*/sources/n1/pilot_design.csv"))
    rows = []
    parts = []
    socket.setdefaulttimeout(10)
    try:
        login = bs.login()
        if login.error_code != "0":
            raise IOError(login.error_msg)
        for r in pd.read_csv(source).itertuples():
            for sym in [r.original, r.alternative]:
                q = bs.query_history_k_data_plus(
                    sym[:2].lower() + "." + sym[2:],
                    "date,time,code,open,high,low,close,volume,amount",
                    start_date=r.start,
                    end_date=r.end,
                    frequency="5",
                    adjustflag="3",
                )
                if q.error_code != "0":
                    rows.append((sym, r.start, r.end, 0, None, q.error_msg))
                    continue
                values = []
                while q.error_code == "0" and q.next():
                    values.append(q.get_row_data())
                if q.error_code != "0":
                    raise IOError(q.error_msg)
                raw = pd.DataFrame(values, columns=q.fields)
                blob = raw.to_csv(index=False).encode()
                rows.append(
                    (
                        sym,
                        r.start,
                        r.end,
                        len(raw),
                        hashlib.sha256(blob).hexdigest(),
                        "",
                    )
                )
                parts.append(raw.assign(instrument=sym))
    except Exception as ex:
        rows.append(("", None, None, 0, None, str(ex)))
    finally:
        try:
            bs.logout()
        except Exception:
            pass
    save(
        "E2b/raw5_receipts.csv",
        pd.DataFrame(rows, columns="symbol start end rows csv_sha256 error".split()),
    )
    if parts:
        save("E2b/raw5.parquet", pd.concat(parts))


if __name__ == "__main__":
    run()

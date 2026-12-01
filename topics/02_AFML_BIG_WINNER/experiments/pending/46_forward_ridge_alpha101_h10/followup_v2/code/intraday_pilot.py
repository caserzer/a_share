from base import *
from tushare46 import query, STORE
import time


def run():
    design = pd.read_csv(next(ROOT.parent.glob("41_*/sources/n1/pilot_design.csv")))
    out = []
    blocked = set()

    def get(api, sym, key, params, freq, throttle=False):
        if api in blocked:
            return
        try:
            data = query(api, params, key)["data"]
            size = len(data["items"])
            out.append((api, sym, key, freq, size, ""))
        except Exception as e:
            err = str(e)
            out.append((api, sym, key, freq, 0, err))
            if "没有接口" in err or "小时" in err or "每天" in err or "日限" in err:
                blocked.add(api)
            elif "分钟" in err and throttle:
                time.sleep(61)
                return get(api, sym, key, params, freq, False)
        save(
            "sources/intraday_pilot.csv",
            pd.DataFrame(
                out, columns="api instrument key frequency rows error".split()
            ),
        )

    for r in design.itertuples():
        for sym in (r.original, r.alternative):
            c = sym[2:] + "." + sym[:2]
            key = sym + "_" + r.start + "_" + r.end
            get(
                "stk_auction_o",
                sym,
                key,
                dict(
                    ts_code=c,
                    start_date=r.start.replace("-", ""),
                    end_date=r.end.replace("-", ""),
                ),
                "open",
            )
    # All six five-minute extracts first. A separately time-stamped opening print permits independent early-window reconciliation.
    for freq in ["5min", "1min"]:
        for r in design.itertuples():
            for sym in [r.original, r.alternative]:
                if "stk_mins" in blocked:
                    break
                c = sym[2:] + "." + sym[:2]
                months = (
                    pd.period_range(r.start, r.end, freq="M")
                    if freq == "1min"
                    else [None]
                )
                for month in months:
                    st = (
                        max(r.start, str(month.start_time.date())) if month else r.start
                    )
                    en = min(r.end, str(month.end_time.date())) if month else r.end
                    key = sym + "_" + st + "_" + en + "_" + freq
                    get(
                        "stk_mins",
                        sym,
                        key,
                        dict(
                            ts_code=c,
                            freq=freq,
                            start_date=st + " 09:00:00",
                            end_date=en + " 15:10:00",
                        ),
                        freq,
                        True,
                    )
                    if "stk_mins" in blocked:
                        break


if __name__ == "__main__":
    run()

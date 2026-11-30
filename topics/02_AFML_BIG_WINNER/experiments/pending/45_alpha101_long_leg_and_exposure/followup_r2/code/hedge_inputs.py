from env45 import *
from fundamental import records


def market_inputs():
    master = next(d for _, d in records("fut_basic")).query("fut_code=='IF'").copy()
    master["expiry"] = pd.to_datetime(master.delist_date)
    master["listing"] = pd.to_datetime(master.list_date)

    def source(name, col):
        frames = [d for _, d in records(name) if col in d]
        return pd.concat(frames, ignore_index=True).drop_duplicates(
            ["ts_code", "trade_date"]
        )

    prices = (
        source("fut_daily", "high")
        .merge(source("ft_limit", "up_limit"), on=["trade_date", "ts_code"], how="left")
        .merge(
            source("fut_settle", "offset_today_fee"),
            on=["trade_date", "ts_code"],
            how="left",
        )
    )
    prices["date"] = pd.to_datetime(prices.trade_date)
    prices.to_parquet(RES / "IF_market.parquet", index=False)
    return master, prices.set_index(["date", "ts_code"]).sort_index()


def main():
    m = market(False)
    f = pd.read_parquet(RES / "scores.parquet")
    ids = target_grid(m, f, "shadow", "Top10")
    a = m.days.get_loc("2020-08-03") + 1
    b = m.days.get_loc("2026-10-12") + 5
    idx = full_index()
    print("index first", idx.index.min())
    out = []
    lib = native()
    for fee in ("paper", "zero", "project"):
        d = replay(lib, m, ids, m.days[a], m.days[b], FEE[fee])
        ry = d.nav.pct_change()
        rx = idx.pct_change(fill_method=None).reindex(d.index)
        beta = ry.rolling(60).cov(rx) / rx.rolling(60).var()
        o = pd.DataFrame(
            dict(
                shadow_nav=d.nav,
                stock=ry,
                market=rx,
                beta=beta,
                beta_lag=beta.shift(),
                theory=ry - beta.shift().clip(lower=0) * rx,
            )
        )
        out.append(o.assign(fee=fee))
    pd.concat(out).to_parquet(RES / "hedge_beta.parquet")
    prepare_choices(m)


def prepare_choices(m):
    src, prices = market_inputs()
    choices = []
    for i in range(m.days.get_loc("2021-01-11"), m.days.get_loc("2026-10-12") + 1):
        t = m.days[i]
        prev = m.days[i - 1]
        valid = src[(src.expiry > m.days[i + 5]) & (src.listing <= prev)].sort_values(
            "expiry"
        )
        sym = valid.iloc[0].ts_code if len(valid) else None
        row = prices.loc[(t, sym)] if (t, sym) in prices.index else None
        choices.append(
            dict(
                date=t,
                contract=sym,
                previous_price=prices.at[(prev, sym), "close"]
                if (prev, sym) in prices.index
                else np.nan,
                missing=",".join(
                    c
                    for c in [
                        "open",
                        "settle",
                        "vol",
                        "up_limit",
                        "down_limit",
                        "trading_fee_rate",
                        "short_margin_rate",
                    ]
                    if row is None or pd.isna(row[c])
                ),
            )
        )
    pd.DataFrame(choices).to_csv(RES / "IF_choices.csv", index=False)


if __name__ == "__main__":
    main()

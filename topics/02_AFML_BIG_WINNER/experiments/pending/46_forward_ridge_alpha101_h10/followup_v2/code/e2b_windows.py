from base import *
from market_sources import frame, STORE
from yuan_books import lot


def run():
    bars = pd.read_parquet(OUT / "E2b/raw5.parquet")
    bars["date"] = pd.to_datetime(bars.date)
    bars["end"] = bars.time.str[8:12]
    for col in ["volume", "amount", "open", "close", "high", "low"]:
        bars[col] = pd.to_numeric(bars[col], errors="coerce")
    assert not bars.duplicated(["date", "instrument", "end"]).any()
    raw = bars.groupby(["date", "instrument"]).agg(
        raw5_count=("end", "size"),
        raw5_total_vol=("volume", "sum"),
        raw5_total_amount=("amount", "sum"),
    )
    daily = pd.read_parquet(OUT / "sources/daily.parquet").set_index(
        ["date", "instrument"]
    )
    raw = raw.join(daily[["vol", "amount", "open"]])
    raw["daily_minus_raw5_shares"] = raw.vol * 100 - raw.raw5_total_vol
    raw["daily_minus_raw5_cny"] = raw.amount * 1000 - raw.raw5_total_amount
    auction = []
    for api in ["stk_auction", "stk_auction_o"]:
        for f in sorted((STORE / api).glob("*.json.gz")):
            z = frame(api, f.name.split(".")[0])
            if api == "stk_auction_o":
                z = z.rename(columns={"close": "price"})
            auction.append(z)
    auc = (
        pd.concat(auction, ignore_index=True).drop_duplicates()
        if auction
        else pd.DataFrame(columns=["ts_code", "trade_date", "vol", "price", "amount"])
    )
    if len(auc):
        auc["date"] = pd.to_datetime(auc.trade_date)
        auc["instrument"] = auc.ts_code.str[-2:] + auc.ts_code.str[:6]
        auc = auc.set_index(["date", "instrument"])
        assert auc.index.is_unique
    bars_by = bars.set_index(["date", "instrument", "end"]).sort_index()
    windows = []
    minute = {}
    minute_batches = []
    opening = []
    for f in sorted((STORE / "stk_mins").glob("*.json.gz")):
        if "_5min." in f.name:
            continue
        unit = frame("stk_mins", f.name.split(".")[0])
        if len(unit):
            unit["date"] = pd.to_datetime(unit.trade_time).dt.normalize()
            unit["end"] = pd.to_datetime(unit.trade_time).dt.strftime("%H%M")
            unit["instrument"] = unit.ts_code.str[-2:] + unit.ts_code.str[:6]
            minute_batches.append(unit)
    if minute_batches:
        for key, g in (
            pd.concat(minute_batches).drop_duplicates().groupby(["date", "instrument"])
        ):
            assert not g.end.duplicated().any()
            minute[key] = g.set_index("end")
    keys = set(raw.index) | set(minute) | (set(auc.index) if len(auc) else set())
    for key in sorted(keys):
        t, sym = key
        a = auc.loc[key] if len(auc) and key in auc.index else None
        separate = False
        if key in minute and key in raw.index:
            g = minute[key]
            labels = ["0930", "0931", "0932", "0933", "0934", "0935"]
            if set(labels) <= set(g.index) and (t, sym, "0935") in bars_by.index:
                opening_row = g.loc["0930"]
                five = bars_by.loc[t, sym, "0935"]
                test = g.loc[labels]
                separate = bool(
                    opening_row.vol > 0
                    and opening_row.high
                    == opening_row.low
                    == opening_row.open
                    == opening_row.close
                    and abs(opening_row.open - raw.loc[key, "open"]) < 0.011
                    and abs(opening_row.amount - opening_row.vol * opening_row.open)
                    <= 1
                    and abs(test.vol.sum() - five.volume) <= 0.51
                    and abs(test.amount.sum() - five.amount) <= 2
                )
                if separate:
                    opening.append(
                        (t, sym, opening_row.vol, opening_row.amount, opening_row.open)
                    )
        if a is not None:
            assert abs(a.amount / a.vol - a.price) < 0.011
            windows.append(
                (
                    t,
                    sym,
                    "auction",
                    "09:25",
                    True,
                    a.vol,
                    a.amount,
                    a.price,
                    a.price,
                    [],
                    [],
                    "independent_matched_price_volume",
                )
            )
        if key not in raw.index and key not in minute:
            continue
        for n in [1, 3]:
            labels = ["0935", "0940", "0945"][:n]
            if key in minute:
                g = minute[key]
                ends = pd.date_range(
                    "2000-01-01 09:31", periods=n * 5, freq="min"
                ).strftime("%H%M")
                if set(ends) <= set(g.index):
                    z = g.loc[ends]
                    known = (
                        "0930" in g.index
                        and a is not None
                        and abs(g.loc["0930", "vol"] - a.vol) < 1
                        and abs(g.loc["0930", "amount"] - a.amount) < 2
                    )
                    u = z.vol > 0
                    units = (
                        (z.loc[u, "amount"] / z.loc[u, "vol"]).between(
                            z.loc[u, "low"] - 0.01, z.loc[u, "high"] + 0.01
                        )
                    ).all()
                    windows.append(
                        (
                            t,
                            sym,
                            "1min",
                            f"first{5 * n}",
                            bool((known or separate) and units),
                            z.vol.sum(),
                            z.amount.sum(),
                            z.amount.sum() / max(z.vol.sum(), 1),
                            (z.amount / z.vol.replace(0, np.nan)).mean(),
                            z.vol.tolist(),
                            (z.amount / z.vol.replace(0, np.nan)).tolist(),
                            "separate_0930_print_plus_independent_5min_sum"
                            if separate
                            else "explicit_0930_auction_crosscheck"
                            if known
                            else "auction_separation_unknown",
                        )
                    )
            if key not in raw.index:
                continue
            z = bars_by.loc[key].reindex(labels)
            if z[["volume", "amount"]].isna().any().any():
                continue
            q = z.volume.to_numpy(float).copy()
            amt = z.amount.to_numpy(float).copy()
            cert = False
            reason = "auction_separation_unknown"
            if separate:
                q[0] -= opening_row.vol
                amt[0] -= opening_row.amount
                cert = True
                reason = "separate_0930_print_plus_independent_5min_sum"
            if a is not None:
                row = raw.loc[key]
                vq = row.daily_minus_raw5_shares
                aq = row.daily_minus_raw5_cny
                # If the raw day and official turnover reconcile including auction, subtract only its independent print.
                if (
                    row.raw5_count == 48
                    and abs(vq) <= 0.51
                    and abs(aq) <= 100
                    and abs(z.iloc[0].open - a.price) < 0.011
                    and q[0] >= a.vol
                    and amt[0] >= a.amount
                ):
                    q[0] -= a.vol
                    amt[0] -= a.amount
                    cert = True
                    reason = "independent_auction_subtracted"
                elif (
                    row.raw5_count == 48
                    and abs(vq - a.vol) <= 0.51
                    and abs(aq - a.amount) <= 100
                ):
                    cert = True
                    reason = "day_sum_excludes_independent_auction"
            val = np.divide(amt, q, out=np.full(len(q), np.nan), where=q > 0)
            unit_ok = (
                (q == 0)
                | (
                    (val >= z.low.to_numpy() - 0.011)
                    & (val <= z.high.to_numpy() + 0.011)
                )
            ).all()
            windows.append(
                (
                    t,
                    sym,
                    "5min",
                    f"first{n * 5}",
                    cert and unit_ok,
                    q.sum(),
                    amt.sum(),
                    amt.sum() / max(q.sum(), 1),
                    np.nanmean(val),
                    q.tolist(),
                    val.tolist(),
                    reason,
                )
            )
    w = pd.DataFrame(
        windows,
        columns="date instrument precision window certified shares amount VWAP TWAP bucket_shares bucket_vwap evidence".split(),
    )
    save("E2b/windows.parquet", w)
    save("E2b/day_reconciliation.csv", raw.reset_index())
    save(
        "E2b/separate_opening_print.csv",
        pd.DataFrame(opening, columns="date instrument shares amount price".split()),
    )
    lookup = {k: v for k, v in w.groupby(["date", "instrument"])}
    coverage = []
    fills = []
    stockdays = []
    for file in sorted((OUT / "E2a").glob("*/*/full/orders.parquet")):
        arm = file.parts[-4]
        capital = int(file.parts[-3])
        t = pd.read_parquet(file)
        t = t[t.status == "external"].copy()
        for stage, g in t.groupby("scope"):
            notional = g.signed_plan.abs().sum()
            count = len(g)
            nd = g.date.nunique()
            for label in ["09:25", "first5", "first15"]:
                obs = (
                    w[w.window == label]
                    .sort_values(["certified", "precision"], ascending=[False, True])
                    .drop_duplicates(["date", "instrument"])
                )
                join = g.merge(
                    obs, on=["date", "instrument"], how="left", validate="m:1"
                )
                yes = join.certified.eq(True)
                bars = join.shares.notna()
                coverage.append(
                    (
                        arm,
                        capital,
                        stage,
                        label,
                        nd,
                        count,
                        notional,
                        join[bars].date.nunique(),
                        bars.sum(),
                        join.signed_plan[bars].abs().sum(),
                        join[yes].date.nunique(),
                        yes.sum(),
                        join.signed_plan[yes].abs().sum(),
                    )
                )
                if arm in ["Rbuf", "mix"] and capital == 20000000:
                    stockdays.append(
                        join[
                            [
                                "scope",
                                "date",
                                "instrument",
                                "signed_plan",
                                "precision",
                                "evidence",
                                "certified",
                            ]
                        ].assign(arm=arm, window=label)
                    )
                for row in join[yes].itertuples():
                    # Seal E2a's legal external quantity and direction before the first bucket.
                    requested = abs(row.signed_shares)
                    remain = requested
                    value = 0.0
                    star = row.instrument.startswith("SH688")
                    units = [row.shares] if label == "09:25" else row.bucket_shares
                    prices = [row.VWAP] if label == "09:25" else row.bucket_vwap
                    twap_done = 0
                    twap_value = 0.0
                    for number, (volume, px) in enumerate(zip(units, prices), 1):
                        q = lot(
                            min(remain, volume * 0.1),
                            star,
                            row.signed_shares < 0,
                            requested,
                        )
                        if q and np.isfinite(px):
                            remain -= q
                            value += q * px
                        scheduled = requested * number / len(units) - twap_done
                        qt = lot(
                            min(scheduled, volume * 0.1),
                            star,
                            row.signed_shares < 0,
                            requested - twap_done,
                        )
                        if qt and np.isfinite(px):
                            twap_done += qt
                            twap_value += qt * px
                    sign = np.sign(row.signed_shares)
                    done = requested - remain
                    twap_cost = sign * done * (row.TWAP - row.price)
                    close = (
                        minute[row.date, row.instrument].loc[
                            "0935" if label == "first5" else "0945", "close"
                        ]
                        if (row.date, row.instrument) in minute
                        and label in ["first5", "first15"]
                        else np.nan
                    )
                    fills.append(
                        (
                            arm,
                            capital,
                            stage,
                            row.date,
                            row.instrument,
                            label,
                            row.precision,
                            requested,
                            done,
                            remain,
                            value,
                            row.price,
                            row.VWAP,
                            row.TWAP,
                            (value - done * row.price) * sign,
                            twap_cost,
                            sign * (done * close - value),
                            row.signed_plan,
                            twap_done,
                            requested - twap_done,
                            twap_value,
                            (twap_value - twap_done * row.price) * sign,
                        )
                    )
    save(
        "E2b/coverage.csv",
        pd.DataFrame(
            coverage,
            columns="arm capital stage window total_days total_orders planned observed_days observed_orders observed_plan certified_days certified_orders certified_plan".split(),
        ),
    )
    save(
        "E2b/paired_fills.parquet",
        pd.DataFrame(
            fills,
            columns="arm capital stage date instrument window precision requested filled remaining value arrival VWAP TWAP incremental_cost full_window_TWAP_cost window_pnl signed_plan twap_filled twap_remaining twap_value twap_incremental_cost".split(),
        ),
    )
    save("E2b/order_windows.parquet", pd.concat(stockdays))


if __name__ == "__main__":
    run()

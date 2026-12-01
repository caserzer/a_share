from base import *
from market_sources import frame
import json, hashlib
from collections import defaultdict


def matrices(m):
    base = OUT / "sources"
    bars = pd.read_parquet(base / "daily.parquet")
    days = m.days
    symbols = m.symbols

    def mat(g, col):
        return (
            g.pivot(index="date", columns="instrument", values=col)
            .reindex(index=days, columns=symbols)
            .to_numpy(float)
        )

    price = {
        k: mat(bars, k) for k in ["open", "high", "low", "close", "pre_close", "vol"]
    }
    halted = ~np.isfinite(price["open"])
    oldclose = pd.read_parquet(book43.PRIVATE / "close.parquet").reindex(
        index=days, columns=symbols
    )
    carry = oldclose.ffill().to_numpy()
    # Only mark actual suspensions for which the original book permits an economic mark.
    for k, plane in [("open", 0), ("close", 1)]:
        miss = ~np.isfinite(price[k]) & np.isfinite(m.planes[plane])
        price[k][miss] = carry[miss]
    price["halted"] = halted
    limit = [np.full(halted.shape, np.nan) for _ in range(2)]
    for j, sym in enumerate(symbols):
        c = sym[2:] + "." + sym[:2]
        file = book43.PRIVATE / "limits" / (c + ".json")
        if not file.exists():
            continue
        data = file.read_bytes()
        assert (
            hashlib.sha256(data).hexdigest()
            == json.loads(file.with_suffix(".receipt.json").read_text())["sha256"]
        )
        rec = json.loads(data)["data"]
        g = pd.DataFrame(rec["items"], columns=rec["fields"])
        ix = days.get_indexer(pd.to_datetime(g.trade_date))
        ok = ix >= 0
        for a, k in zip(limit, ["up_limit", "down_limit"]):
            a[ix[ok], j] = g.loc[ok, k]
    price["up"], price["down"] = limit
    record = defaultdict(list)
    div = pd.read_parquet(base / "dividend.parquet")
    div = div[
        div.div_proc.eq("实施") & div.record_date.notna() & div.ex_date.notna()
    ].copy()
    div[["cash_div_tax", "stk_div"]] = div[["cash_div_tax", "stk_div"]].fillna(0)
    cols = [
        "instrument",
        "record_date",
        "ex_date",
        "pay_date",
        "div_listdate",
        "cash_div_tax",
        "stk_div",
    ]
    div = div[cols].drop_duplicates()
    # Multiple distributions on one economic date can contain duplicate components.
    # Validate combined cash/stock against the ex-reference price; report all ambiguities.
    conflicts = []
    for (sym, rd, ex), g in div.groupby(cols[:3]):
        j = symbols.get_indexer([sym])[0]
        i = days.get_indexer([pd.Timestamp(rd)])[0]
        e = days.get_indexer([pd.Timestamp(ex)])[0]
        if min(i, j, e) < 0 or ex < "20210101" or ex > "20261012":
            continue
        cash = g.cash_div_tax.to_numpy()
        bonus = g.stk_div.to_numpy()
        policies = (
            [np.ones(len(g), bool), *[np.arange(len(g)) == h for h in range(len(g))]]
            if len(g) > 1
            else [np.array([True])]
        )
        pc = price["close"][i, j]
        observed = price["pre_close"][e, j]
        # Select only a source-published row or all distinct published distributions.
        diffs = [
            abs((pc - cash[u].sum()) / (1 + bonus[u].sum()) - observed)
            for u in policies
        ]
        mask = (
            policies[int(np.argmin(diffs))] if np.isfinite(diffs).any() else policies[0]
        )
        if len(g) > 1:
            conflicts.append(
                (
                    sym,
                    rd,
                    ex,
                    len(g),
                    mask.sum(),
                    min(diffs),
                    cash[mask].sum(),
                    bonus[mask].sum(),
                )
            )
        for row in g[mask].itertuples():
            pay = (
                days.searchsorted(pd.Timestamp(row.pay_date))
                if row.cash_div_tax > 0 and pd.notna(row.pay_date)
                else e
            )
            listed = (
                days.searchsorted(pd.Timestamp(row.div_listdate))
                if row.stk_div > 0 and pd.notna(row.div_listdate)
                else e
            )
            record[i].append((j, e, pay, listed, row.cash_div_tax, row.stk_div))
    price["record"] = record
    rights = pd.read_parquet(
        next(
            ROOT.parent.glob(
                "24_*/outputs/local_cache/corporate_actions/RPT_IPO_ALLOTMENT_all.parquet"
            )
        )
    )
    price["rights"] = defaultdict(list)
    for row in rights.itertuples():
        sym = ("SH" if row.SECURITY_CODE.startswith("6") else "SZ") + row.SECURITY_CODE
        if sym in symbols and pd.Timestamp(row.EQUITY_RECORD_DATE) in days:
            price["rights"][days.get_loc(pd.Timestamp(row.EQUITY_RECORD_DATE))].append(
                (
                    symbols.get_loc(sym),
                    float(row.PLACING_RATIO) / 10,
                    float(row.ISSUE_PRICE),
                )
            )
    save(
        "E2a/distribution_resolution.csv",
        pd.DataFrame(
            conflicts,
            columns="instrument record ex rows selected reference_residual cash_per_share stock_per_share".split(),
        ),
    )
    master = (
        pd.read_parquet(base / "stock_basic.parquet")
        .drop_duplicates("instrument")
        .set_index("instrument")
    )
    price["star"] = master.market.reindex(symbols).eq("科创板").to_numpy()
    price["board"] = master.market.reindex(symbols).to_numpy()
    price["mergers"] = {}
    for old, new, start, listing, ratio in [
        ("SH600837", "SH601211", "2025-03-04", "2025-03-17", 0.62),
        ("SH601989", "SH600150", "2025-09-05", "2025-09-16", 0.1339),
    ]:
        j, k = symbols.get_indexer([old, new])
        a, b = days.get_indexer(pd.to_datetime([start, listing]))
        price["mergers"][a] = (j, k, b, ratio)
        for key in ["open", "close"]:
            price[key][a:b, j] = price[key][a:b, k] * ratio
    return price

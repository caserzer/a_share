"""Rebuild dated P&L by real purchase lot, then aggregate at independent SW levels."""

from collections import defaultdict
import multiprocessing as mp
from diagnostics51 import *
from paths47 import PRIVATE

DEST = OUT / "attribution"


def input_frames(key):
    if key == PARENT:
        root = EP50 / "followup_r1/results/F0"

        def read(n):
            return pd.read_parquet(root / f"{PARENT}_{n}.parquet").rename(
                columns={"sleeve": "p"}
            )

        e = read("events")
        f = e[e.kind == "trade"].rename(
            columns={"quantity": "shares", "price_CNY": "price", "fee_CNY": "fee"}
        )
        a = e[e.kind != "trade"].copy()
        a["value"] = np.where(
            a.kind.str.startswith("dividend"), a.amount_CNY, a.quantity
        )
        a["kind"] = a.kind.replace(
            {
                "dividend_entitlement": "entitlement",
                "dividend_payment": "payment",
                "listing": "listed",
            }
        )
        return parent_daily(), 10, read("positions"), f, a
    receipt = json.loads((OUT / key / "receipt.json").read_text())
    return (
        account(key),
        receipt["params"].get("rs", 5),
        ledger(key, "custody"),
        ledger(key, "flows"),
        ledger(key, "actions"),
    )


def lots(key):
    d, rs, stock, flow, actions = input_frames(key)
    groups = lambda frame: {i: g for i, g in frame[frame.i <= end].groupby("i")}
    flows, acts = groups(flow), groups(actions)
    lot = {}  # (sleeve, security, opening session) -> [listed, pending]
    record = {}
    rows = []
    for i in range(d.i.iloc[0], end + 1):
        previous = {k: sum(v) for k, v in lot.items()}
        # [signed transactions, fees, dividend accrued, payment, share entitlement, listing]
        movement = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0, 0])
        if i in acts:
            for e in acts[i].itertuples():
                p, j = e.p, e.j
                if e.kind in ("entitlement", "share_entitlement", "payment"):
                    if e.kind == "payment":
                        # Payment moves the existing claim into cash and earns no second P&L.
                        movement[p, j, -1][3] += e.value
                        continue
                    events = [
                        x
                        for x in market.actions[i]
                        if x[0] == j and x[2 if e.kind == "entitlement" else 4]
                    ]
                    assert len(events) == 1, (i, j, events)
                    r = events[0][1]
                    source = record[r, p, j]
                    ids = list(source)
                    weights = np.array(list(source.values()))
                    if e.kind == "entitlement":
                        for k, w in source.items():
                            movement[k][2] += e.value * w / weights.sum()
                    else:
                        for k, q in zip(
                            ids, parent.allocate(int(e.value), weights).astype(int)
                        ):
                            lot.setdefault(k, [0, 0])[1] += q
                            movement[k][4] += q
                elif e.kind == "listed":
                    outstanding = {
                        k: v[1] for k, v in lot.items() if k[:2] == (p, j) and v[1]
                    }
                    assert sum(outstanding.values()) == e.value
                    for k, q in outstanding.items():
                        lot[k][0] += q
                        lot[k][1] -= q
                        movement[k][5] += q
                else:
                    raise ValueError(("unexpected common-window action", i, e.kind))
        if i in flows:
            for e in flows[i].itertuples():
                if e.shares >= 0:
                    k = e.p, e.j, i
                    lot.setdefault(k, [0, 0])[0] += e.shares
                    movement[k][0] += e.shares * e.price
                    movement[k][1] += e.fee
                else:
                    remaining = -e.shares
                    keys = sorted(
                        k for k, v in lot.items() if k[:2] == (e.p, e.j) and v[0]
                    )
                    for k in keys:
                        qty = min(remaining, lot[k][0])
                        lot[k][0] -= qty
                        movement[k][0] -= qty * e.price
                        movement[k][1] += e.fee * qty / (-e.shares)
                        remaining -= qty
                        if remaining == 0:
                            break
                    assert remaining == 0
        lot = {k: v for k, v in lot.items() if sum(v)}
        for j in market.records[i]:
            for k, v in lot.items():
                if k[1] == j and v[0]:
                    record.setdefault((i, k[0], j), {})[k] = v[0]
        if i <= start:
            continue
        for k in previous.keys() | lot.keys() | movement.keys():
            p, j, entry = k
            old = previous.get(k, 0)
            q = sum(lot.get(k, (0, 0)))
            oldval = old * market.cl[i - 1, j] if old else 0
            value = q * market.cl[i, j] if q else 0
            money, fee, div, pay, bonus, listed = movement[k]
            pnl = value - oldval - money + div - fee
            rows.append(
                (
                    i,
                    p,
                    j,
                    entry,
                    "ridge" if p < rs else "h5",
                    old,
                    q,
                    oldval,
                    value,
                    money,
                    fee,
                    div,
                    pay,
                    bonus,
                    listed,
                    pnl,
                )
            )
    cols = "i p j opening_i leg prev_qty end_qty prev_value end_value trade_cash_out fee entitlement payment share_entitlement listing pnl".split()
    x = pd.DataFrame(rows, columns=cols)
    expected = (
        stock[(stock.i > start) & (stock.i <= end)]
        .assign(q=lambda s: s.shares + s.pending)
        .set_index(["i", "p", "j"])
        .q
    )
    gap = x.groupby(["i", "p", "j"]).end_qty.sum().sub(expected, fill_value=0)
    assert gap.abs().max() == 0
    z = d.loc[PEAK:TROUGH]
    base = z.nav.iloc[0]
    diff = z.set_index("i").nav.diff().iloc[1:] - x.groupby("i").pnl.sum()
    assert diff.abs().max() < 0.005, (key, diff.abs().max())
    for leg in ("ridge", "h5"):
        error = (
            z.set_index("i")[leg + "_nav"]
            .diff()
            .iloc[1:]
            .sub(x[x.leg == leg].groupby("i").pnl.sum(), fill_value=0)
        )
        assert error.abs().max() < 0.005
    x["fund_contribution"] = x.pnl / base
    x["symbol"] = market.symbols[x.j].to_numpy()
    x["date"] = parent.DAYS[x.i]
    x["opening_date"] = pd.Series(parent.DAYS[np.maximum(x.opening_i, 0)]).where(
        x.opening_i >= 0
    )
    fields = pd.DataFrame(
        [industry_map[k] for k in zip(x.i, x.j)],
        columns=["L2", "L2_name", "L3", "L3_name"],
    )
    x = x.join(fields)
    path = DEST / key
    path.mkdir(parents=True, exist_ok=True)
    x.to_parquet(path / "lots.parquet", compression="zstd", index=False)
    detail = []
    for name, cols in [
        ("security", ["symbol"]),
        ("rotation", ["opening_date"]),
        ("leg", ["leg"]),
        ("L2", ["L2", "L2_name"]),
        ("L3", ["L3", "L3_name"]),
        ("day", ["date"]),
    ]:
        g = x.groupby(cols, dropna=False).agg(
            pnl=("pnl", "sum"),
            gross_value_days=("prev_value", "sum"),
            fee=("fee", "sum"),
        )
        g.index = g.index.map(
            lambda idx: " ".join(map(str, idx)) if isinstance(idx, tuple) else str(idx)
        )
        g["exposure_fraction"] = g.gross_value_days / x.prev_value.sum()
        g["contribution"] = g.pnl / base
        detail.append(g.rename_axis("item").reset_index().assign(group=name))
    summary = pd.concat(detail, ignore_index=True)
    summary["key"] = key
    summary.to_parquet(path / "summary.parquet", index=False)
    return dict(
        key=key,
        rows=len(x),
        share_error=0,
        daily_money_error=diff.abs().max(),
        window_residual_CNY=diff.sum(),
        reserve_pnl=0,
        fees=x.fee.sum(),
        L2_covered=1 - x[x.L2 == "UNKNOWN"].prev_value.sum() / x.prev_value.sum(),
        L3_covered=1 - x[x.L3 == "UNKNOWN"].prev_value.sum() / x.prev_value.sum(),
    )


def main():
    global market, start, end, industry_map
    market = load_market()
    start, end = parent.DAYS.get_indexer(pd.to_datetime([PEAK, TROUGH]))
    DEST.mkdir(exist_ok=True)
    # Join once on the actual observed symbol/session pairs, retaining boundary dates as UNKNOWN.
    cache = DEST / "industry_membership.parquet"
    if cache.exists():
        mapping = pd.read_parquet(cache)
    else:
        source = pd.read_parquet(
            Path.home() / ".cache/a_share/ep32/industry_v1/members.parquet"
        )
        source["symbol"] = source.ts_code.str[-2:] + source.ts_code.str[:6]
        source["begin"] = pd.to_datetime(source.in_date, format="%Y%m%d")
        source["finish"] = pd.to_datetime(source.out_date, format="%Y%m%d")
        maps = []
        for j, symbol in enumerate(market.symbols):
            part = source[source.symbol == symbol]
            dates = parent.DAYS[start + 1 : end + 1]
            begin = part.begin.to_numpy()
            finish = part.finish.to_numpy()
            ds = dates.to_numpy()[:, None]
            eligible = (begin < ds) & (np.isnat(finish) | (ds < finish))
            boundary = ((begin == ds) | (finish == ds)).any(axis=1)
            labels = []
            for level in (2, 3):
                pairs = part[[f"l{level}_code", f"l{level}_name"]]
                found = np.zeros(len(dates), int)
                code = np.full(len(dates), "UNKNOWN", object)
                name = code.copy()
                for pair in (
                    pairs.dropna().drop_duplicates().itertuples(index=False, name=None)
                ):
                    hit = eligible[:, (pairs.to_numpy() == pair).all(axis=1)].any(
                        axis=1
                    )
                    found += hit
                    code[hit], name[hit] = pair
                invalid = (
                    boundary
                    | (found != 1)
                    | eligible[:, pairs.isna().any(axis=1)].any(axis=1)
                )
                code[invalid] = name[invalid] = "UNKNOWN"
                labels.extend([code, name])
            maps.extend(
                (start + 1 + ix, j, *values) for ix, values in enumerate(zip(*labels))
            )
        mapping = pd.DataFrame(maps, columns="i j L2 L2_name L3 L3_name".split())
        mapping.to_parquet(cache, index=False, compression="zstd")
    industry_map = {
        tuple(r[:2]): tuple(r[2:]) for r in mapping.itertuples(index=False, name=None)
    }
    arms = list(dict.fromkeys(a for _, a in band.diagnostic_arms()))
    keys = [PARENT] + [diagkey(a, capped) for a in arms for capped in (False, True)]
    with mp.get_context("fork").Pool(6) as pool:
        audits = list(pool.imap_unordered(lots, keys))
    pd.DataFrame(audits).to_csv(DEST / "audit.csv", index=False)
    subs = {
        k: pd.read_parquet(DEST / k / "summary.parquet").set_index(["group", "item"])
        for k in keys
    }
    gaps = []
    for a in arms:
        o, c = diagkey(a, False), diagkey(a, True)
        for left, right in [(o, PARENT), (c, PARENT), (o, c)]:
            delta = (
                subs[right].contribution.sub(subs[left].contribution, fill_value=0)
                * 100
            )
            gaps.append(
                delta.rename("extra_depth_pp")
                .reset_index()
                .assign(candidate=left, reference=right)
            )
    pd.concat(gaps).sort_values(
        ["candidate", "reference", "group", "extra_depth_pp"],
        ascending=[True, True, True, False],
    ).to_parquet(DEST / "ranked_gaps.parquet", index=False, compression="zstd")


if __name__ == "__main__":
    main()

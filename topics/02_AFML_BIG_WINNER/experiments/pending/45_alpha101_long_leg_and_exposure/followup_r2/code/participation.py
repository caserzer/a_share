"""Paired close-to-close upside participation and instrument-level turnover gaps."""

from env45 import BASE, RES, full_index
from followup_statistics import account
import pandas as pd


def upside_participation():
    rows = []
    benchmark = full_index().pct_change(fill_method=None)
    periods = pd.read_csv(RES / "absolute_accounts.csv")
    for r in periods.itertuples():
        if r.arm in ("dynamic", "unhedged"):
            d = pd.read_parquet(RES / "hedge" / r.fee / r.arm / f"{r.scope}.parquet")
        else:
            d = account(r.arm, r.fee, r.scope)
        marks = d.iloc[:-1] if r.complete else d
        returns = pd.concat(
            [marks.nav.pct_change().rename("account"), benchmark.rename("index")],
            axis=1,
            join="inner",
        ).dropna()
        up = returns.loc[returns["index"] > 0]
        rows.append(
            (
                r.fee,
                r.scope,
                r.arm,
                len(returns),
                len(up),
                up.account.sum() / up["index"].sum() if len(up) else None,
            )
        )
    pd.DataFrame(
        rows,
        columns=[
            "fee",
            "scope",
            "arm",
            "paired_closes",
            "index_up_days",
            "upside_participation",
        ],
    ).to_csv(RES / "upside.csv", index=False)


def missing_instruments():
    market = next(BASE.parent.glob("36_*/private"))
    members = pd.read_parquet(market / "daily_members.parquet").loc["2021":"2026-10-12"]
    amount = pd.read_parquet(market / "money.parquet").reindex_like(members)
    volume = pd.read_parquet(market / "volume.parquet").reindex_like(members)
    opening = pd.read_parquet(market / "opening_trade_status_v2.parquet").reindex_like(
        members
    )
    events = pd.read_parquet(market / "suspensions/daily.parquet")
    events["date"] = pd.to_datetime(events.trade_date)
    events["instrument"] = events.ts_code.str[-2:] + events.ts_code.str[:6]
    events = events.set_index(["date", "instrument"]).sort_index()
    rows = []
    for day, sym in (members & amount.isna()).stack().loc[lambda s: s].index:
        cases = (
            events.loc[[(day, sym)]] if (day, sym) in events.index else events.iloc[:0]
        )
        v = volume.at[day, sym]
        op = opening.at[day, sym]
        full_day = (
            len(cases) > 0
            and cases.suspend_type.eq("S").all()
            and cases.suspend_timing.isna().all()
        )
        zero = full_day and op == 0 and (pd.isna(v) or v == 0)
        rows.append(
            (
                day,
                sym,
                v,
                op,
                len(cases),
                full_day,
                "suspension_zero" if zero else "unknown",
            )
        )
    frame = pd.DataFrame(
        rows,
        columns=[
            "date",
            "instrument",
            "volume",
            "opening_status",
            "events",
            "full_day_proxy",
            "treatment",
        ],
    )
    frozen = pd.read_csv(RES / "turnover_inputs.csv", parse_dates=["date"]).set_index(
        "date"
    )
    by_day = (
        frame.groupby(["date", "treatment"])
        .size()
        .unstack(fill_value=0)
        .reindex(frozen.index, fill_value=0)
    )
    assert (by_day.suspension_zero == frozen.suspension_zero).all()
    assert (by_day.unknown == frozen.unknown_members).all()
    frame.to_csv(RES / "turnover_gaps.csv", index=False)


def attribution():
    from collections import defaultdict, deque

    periods = pd.read_csv(RES / "periods.csv")
    data = []
    for (fee, scope), group in periods.groupby(["fee", "scope"]):
        nav = group.set_index("arm").net
        pairs = [
            ("B11", "E1"),
            ("B00", "E1"),
            ("B01", "B00"),
            ("B11", "B10"),
            ("B10", "B00"),
            ("B11", "B01"),
        ]
        for arm, reference in pairs:
            data.append(
                (fee, scope, arm + " - " + reference, nav[arm] - nav[reference])
            )
        interaction = (nav.B11 - nav.B10) - (nav.B01 - nav.B00)
        data.append((fee, scope, "interaction", interaction))
    pd.DataFrame(data, columns=["fee", "scope", "contrast", "net_difference"]).to_csv(
        RES / "B_period_contrasts.csv", index=False
    )
    matches = []
    for path in sorted((RES / "hedge").glob("*/*/*_orders.parquet")):
        lots = defaultdict(deque)
        orders = pd.read_parquet(path)
        for r in orders.itertuples():
            q = int(r.lots)
            assert q > 0
            if r.side == "open_short":
                lots[r.contract].append([r.date, q])
                continue
            assert r.side == "close_prior"
            while q:
                before = lots[r.contract][0]
                filled = min(before[1], q)
                assert before[0] < r.date
                matches.append(
                    (
                        path.parents[1].name,
                        path.parent.name,
                        path.stem.split("_")[0],
                        r.contract,
                        before[0],
                        r.date,
                        filled,
                        r.fee * filled / r.lots,
                    )
                )
                q -= filled
                before[1] -= filled
                if not before[1]:
                    lots[r.contract].popleft()
        assert not any(lots.values())
    pd.DataFrame(
        matches,
        columns=[
            "fee",
            "mode",
            "scope",
            "contract",
            "open_date",
            "close_date",
            "lots",
            "close_fee",
        ],
    ).to_csv(RES / "IF_close_lots.csv", index=False)


if __name__ == "__main__":
    attribution()
    upside_participation()
    missing_instruments()

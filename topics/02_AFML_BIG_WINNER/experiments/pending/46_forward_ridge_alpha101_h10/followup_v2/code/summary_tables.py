from base import *
from collections import defaultdict


def compute():
    m = book43.book(False)
    idx = full_index()
    stage_ref = pd.read_csv(RESULT / "mix_months.csv")
    stats = []
    monthly_rows = []
    fills = []
    cov = []
    roundtrip = []
    market = pd.read_parquet(OUT / "sources/daily.parquet")
    master = pd.read_parquet(OUT / "sources/stock_basic.parquet")
    source = market[["date", "instrument", "open", "close", "pre_close"]]
    factors = pd.read_parquet(
        OUT / "sources/adj_factor.parquet", columns=["date", "instrument", "adj_factor"]
    )
    source = source.merge(factors, how="left", validate="1:1")
    for file in sorted((OUT / "E2a").glob("*/*/*/daily.parquet")):
        arm, cap, tariff = file.parts[-4:-1]
        cap = int(cap)
        acct_budget = cap * ({"separate_R": 0.7, "separate_H": 0.3}.get(arm, 1))
        d = pd.read_parquet(file)
        tag = dict(arm=arm, capital=cap, tariff=tariff)
        for scope, g in d.groupby("scope"):
            g = g.set_index("date")
            assert g.index.is_unique
            residual = (g.cash + g.equity + g.claims - g.nav).abs().max()
            assert g.cash.min() >= -0.01 and residual < 0.01
            close = g.iloc[:-1]
            market_nav = idx.loc[close.index]
            active = close.nav.pct_change() - market_nav.pct_change()
            relative = close.nav / market_nav
            fees = g.commission + g.transfer + g.stamp
            stats.append(
                dict(
                    **tag,
                    scope=scope,
                    days=len(g),
                    first=g.index[0],
                    last=g.index[-1],
                    net=g.nav.iloc[-1] / acct_budget - 1,
                    common_net=close.nav.iloc[-1] / close.nav.iloc[0] - 1,
                    index_net=market_nav.iloc[-1] / market_nav.iloc[0] - 1,
                    net_excess=close.nav.iloc[-1] / close.nav.iloc[0]
                    - market_nav.iloc[-1] / market_nav.iloc[0],
                    IR=active.mean() / active.std() * np.sqrt(252),
                    relative_MDD=(relative / relative.cummax() - 1).min(),
                    MDD=(g.nav / g.nav.cummax().clip(lower=acct_budget) - 1).min(),
                    mean_cash=(g.cash / g.nav).mean(),
                    mean_stocks=g.positions.mean(),
                    planned_external=g.planned_external.sum(),
                    filled=g.filled.sum(),
                    fill_rate=g.filled.sum() / g.planned_external.sum(),
                    discarded=g.discarded.sum(),
                    blocked=g.blocked.sum(),
                    min_triggers=g.min_triggers.sum(),
                    trades=g.trades.sum(),
                    trigger_rate=g.min_triggers.sum() / max(1, g.trades.sum()),
                    commission=g.commission.sum(),
                    stamp=g.stamp.sum(),
                    transfer=g.transfer.sum(),
                    cash_identity=residual,
                    min_cash=g.cash.min(),
                )
            )
            if scope.startswith("seg"):
                mo = monthly(
                    close.assign(fee=fees, buy=g.filled, sell=0, crossed=0), m.days
                ).reset_index()
                assert set(mo.month) == set(stage_ref.query("stage==@scope").month)
                monthly_rows.append(mo.assign(**tag, stage=scope))
                fills.append(
                    dict(
                        **tag,
                        scope=scope,
                        days=len(g),
                        blocked_buy=g.blocked_buy.sum(),
                        blocked_sell=g.blocked_sell.sum(),
                        blocked_buy_initial=g.blocked_buy.sum() / acct_budget,
                        blocked_buy_daily=g.blocked_buy.sum() / acct_budget / len(g),
                        blocked_buy_planned_target=g.blocked_buy.sum() / g.target.sum(),
                        blocked_buy_planned_external_buy=g.blocked_buy.sum()
                        / g.planned_external_buy.sum(),
                    )
                )
        if tariff == "full":
            t = pd.read_parquet(file.with_name("orders.parquet"))
            t = t.merge(
                source, on=["date", "instrument"], how="left", validate="m:1"
            ).merge(
                master[["instrument", "market"]].drop_duplicates(),
                on="instrument",
                how="left",
                validate="m:1",
            )
            ext = t[t.status == "external"]
            assert (
                ext.loc[
                    ext.signed_shares.ne(0), ["open", "close", "market", "adj_factor"]
                ]
                .notna()
                .all()
                .all()
            )
            u = t.assign(
                source_raw=t.open.notna() & t.close.notna(),
                amount=t.signed_plan.abs(),
                known_amount=t.signed_plan.abs().where(t.open.notna(), 0),
            )
            by = (
                u.groupby(["scope", "date", "instrument"])
                .agg(
                    raw_open=("open", "first"),
                    raw_close=("close", "first"),
                    pre_close=("pre_close", "first"),
                    adjustment=("adj_factor", "first"),
                    board=("market", "first"),
                    plan=("amount", "sum"),
                    known_amount=("known_amount", "sum"),
                    orders=("status", "size"),
                    filled=("value", "sum"),
                )
                .reset_index()
            )
            if arm in ["Rbuf", "mix"]:
                save(f"E2a/{arm}/{cap}/source_coverage.parquet", by)
            for stage, part in by.groupby("scope"):
                cov.append(
                    dict(
                        **tag,
                        stage=stage,
                        stock_days=len(part),
                        orders=part.orders.sum(),
                        known_raw_stock_days=part.raw_open.notna().sum(),
                        planned=part.plan.sum(),
                        raw_covered_plan=part.known_amount.sum(),
                        no_daily_raw_plan=part.plan.sum() - part.known_amount.sum(),
                        board_unknown=part.board.isna().sum(),
                    )
                )
            al = pd.read_parquet(file.with_name("allocations.parquet"))
            al["instrument"] = m.symbols[al.stock]
            rt = al.groupby(["scope", "date", "instrument"])[
                ["shares", "external", "fee_cent"]
            ].sum()
            rr = (
                ext.assign(
                    fee_cent=ext.commission_cent + ext.stamp_cent + ext.transfer_cent
                )
                .groupby(["scope", "date", "instrument"])[["signed_shares", "fee_cent"]]
                .sum()
            )
            rt, rr = rt.align(rr, join="outer", axis=0, fill_value=0)
            for err in [
                rt.shares - rr.signed_shares,
                rt.external - rr.signed_shares,
                rt.fee_cent - rr.fee_cent,
            ]:
                assert err.abs().max() == 0
            sl = (
                pd.read_parquet(file.with_name("sleeves.parquet"))
                .groupby(["scope", "date"])[["cash_cent", "equity"]]
                .sum()
            )
            on = d.set_index(["scope", "date"]).loc[sl.index]
            assert (abs(sl.cash_cent / 100 - on.cash) < 0.01).all() and (
                abs(sl.equity - on.equity) < 0.01
            ).all()
            roundtrip.append(
                dict(
                    **tag,
                    broker_stock_days=len(rt),
                    sleeve_valuation_days=len(sl),
                    cash_error=(sl.cash_cent / 100 - on.cash).abs().max(),
                    equity_error=(sl.equity - on.equity).abs().max(),
                    external_share_error=0,
                    fee_error_cent=0,
                )
            )
    stat = pd.DataFrame(stats)
    save("E2a/metrics.csv", stat)
    save("E2a/coverage.csv", pd.DataFrame(cov))
    save("E2a/blocked.csv", pd.DataFrame(fills))
    save("E2a/reconciliation.csv", pd.DataFrame(roundtrip))
    mos = pd.concat(monthly_rows)
    save("E2a/months.parquet", mos)
    cs = []
    for cap, g in mos.query("tariff=='full'").groupby("capital"):
        p = g.pivot(index=["stage", "month"], columns="arm", values="net")
        for left, right in [
            ("B3_10_10", "B3_5_10"),
            ("B3_10_30", "B3_5_30"),
            ("blend", "mix"),
            ("timing", "Rbuf"),
        ]:
            cs.extend(
                dict(**r, capital=cap)
                for r in contrasts(
                    left + "-" + right,
                    (p[left] - p[right]).rename("delta").reset_index(),
                )
            )
        # Separate brokers drift. Calculate returns from combined marked capital.
        dr = pd.read_parquet(
            OUT / f"E2a/separate_R/{cap}/full/daily.parquet"
        ).set_index(["scope", "date"])
        dh = pd.read_parquet(
            OUT / f"E2a/separate_H/{cap}/full/daily.parquet"
        ).set_index(["scope", "date"])
        sep = dr.nav + dh.nav
        one = pd.read_parquet(OUT / f"E2a/mix/{cap}/full/daily.parquet").set_index(
            ["scope", "date"]
        )
        sep = (
            sep.rename("separate_nav").to_frame().join(one.nav.rename("one_broker_nav"))
        )
        save(f"E2a/separate_{cap}.parquet", sep.reset_index())
    save("E2a/model_contrasts.csv", pd.DataFrame(cs))
    gs = stat.query(
        "arm in ['mix','Rbuf'] and scope in ['seg1','seg2'] and tariff=='full'"
    )
    gate = (
        gs.groupby(["arm", "capital"])
        .agg(
            scopes=("scope", "nunique"),
            min_fill=("fill_rate", "min"),
            min_cash=("min_cash", "min"),
            min_excess=("net_excess", "min"),
        )
        .reset_index()
    )
    gate["daily_gate"] = (
        gate.scopes.eq(2) & gate.min_fill.ge(0.90) & gate.min_cash.ge(-0.01)
    )
    save("E2a/gate.csv", gate)


def i3():
    p = OUT / "I2"
    base = pd.read_parquet(p / "heldout_months.parquet").query("arm=='B'")
    z = pd.read_parquet(p / "z_months.parquet")
    v = z.merge(base, on=["stage", "month"], validate="1:1")
    save(
        "I3/contrasts.csv",
        pd.DataFrame(
            contrasts("industry_z-original_B", v.assign(delta=v.net_x - v.net_y))
        ),
    )


def b4():
    rows = []
    exceptions = []
    for fee in ["project", "paper"]:
        for stage in ["seg1", "seg2"]:
            path = OUT / "B3_B4/orders"
            arms = ["C1", "legacy", "exact", "short10"]
            daily = (
                pd.read_parquet(OUT / "B3_B4/daily.parquet")
                .query("tariff==@fee and stage==@stage")
                .set_index(["arm", "date"])
            )
            for a, b in zip(arms[1:], arms):
                ta = pd.read_parquet(path / f"{stage}_{fee}_{a}.parquet")
                tb = pd.read_parquet(path / f"{stage}_{fee}_{b}.parquet")
                sets = []
                for tr in [ta, tb]:
                    sets.append(tr[tr.target > 0].groupby("day").stock.agg(set))
                for day in sets[0].index.union(sets[1].index):
                    x = sets[0].get(day, set())
                    y = sets[1].get(day, set())
                    rows.append(
                        (
                            stage,
                            fee,
                            a + "-" + b,
                            day,
                            len(x & y),
                            len(x | y),
                            sorted(x - y),
                            sorted(y - x),
                        )
                    )
                g = daily.loc[a]
                v = daily.loc[b]
                ex = g.gross_pnl - v.gross_pnl
                net = g.nav.diff().fillna(g.nav.iloc[0] - 1) - v.nav.diff().fillna(
                    v.nav.iloc[0] - 1
                )
                np.testing.assert_allclose(net, ex - g.fee + v.fee, atol=1e-10)
                exceptions.append(
                    pd.DataFrame(
                        dict(gross_opportunity=ex, fees=g.fee - v.fee, net_gain=net)
                    )
                    .reset_index()
                    .assign(stage=stage, tariff=fee, contrast=a + "-" + b)
                )
    save(
        "B3_B4/daily_target_overlap.parquet",
        pd.DataFrame(
            rows,
            columns="stage fee contrast day overlap union admitted displaced".split(),
        ),
    )
    save("B3_B4/b4_gross_fee_bridge.parquet", pd.concat(exceptions))


if __name__ == "__main__":
    compute()
    i3()
    b4()

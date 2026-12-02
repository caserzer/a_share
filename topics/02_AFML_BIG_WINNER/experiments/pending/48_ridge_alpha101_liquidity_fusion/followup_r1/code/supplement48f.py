"""Independent continuity checks and additional paired attribution summaries."""

from common48f import *
from results48f import relbook
from env45 import FOLLOW
import json

NAMES = {
    "M2_liq_drift": "M2_liq_cont_drift",
    "M2_liq_cut": "M2_liq_cont_cut_only",
    "M2_liq_band": "M2_liq_cont_band65_75",
    "M2_band": "M2_cont_band65_75",
    "M2_liq_annual": "M2_liq_cont_annual",
}


def boundary(m):
    cut = DAYS.get_loc("2025-03-03")
    root = OUT / "R1_2"
    raw = pd.read_parquet(E46 / "followup_v2/results/sources/daily.parquet").set_index(
        ["date", "instrument"]
    )
    orig = pd.read_parquet(E46 / "followup_v2/results/M4/preflight.parquet")
    assert (
        orig.pass_bridge.all()
        and pd.read_csv(E46 / "followup_v2/results/M4/no_trade_bridge.csv").valid.all()
    )
    rows = []
    transfers = []
    for label in NAMES:
        path = root / label
        h = pd.read_parquet(path / "boundary_holdings.parquet")
        qty = h.groupby("j")[["shares", "pending"]].sum().sum(axis=1)
        for j, q in qty.items():
            sym = m.symbols[j]
            prev = m.cl[cut - 1, j]
            op = m.op[cut, j]
            close = m.cl[cut, j]
            key = (DAYS[cut], sym)
            if key in raw.index:
                a = raw.loc[key]
                p = raw.loc[(DAYS[cut - 1], sym)]
                err = max(abs(op - a.open), abs(close - a.close), abs(prev - p.close))
                rel = max(
                    abs(op / prev - a.open / a.pre_close),
                    abs(close / prev - a.close / a.pre_close),
                )
                passed = err < 1e-8 and rel <= 0.00011
                source = "independent_ep46_daily"
            else:
                err = max(abs(op - prev), abs(close - prev))
                rel = err / prev
                passed = (
                    not m.buy[cut, j]
                    and not m.sell[cut, j]
                    and err == 0
                    and not any(v[0] == j for v in m.actions.get(cut, []))
                    and (orig.instrument == sym).any()
                )
                source = "suspended_unchanged_mark_and_M4_bridge"
            assert passed, (sym, prev, op, close, err, rel)
            rows.append(
                (
                    NAMES[label],
                    sym,
                    q,
                    prev,
                    op,
                    close,
                    q * prev,
                    q * op,
                    q * close,
                    err,
                    rel,
                    source,
                )
            )
        t = pd.read_csv(path / "transfers.csv")
        d = pd.read_parquet(path / "daily.parquet")
        tj = (
            t.pivot_table(index="i", columns="event", values="cents", aggfunc="sum")
            .reindex(index=d.i, columns=["transfer", "unlock"])
            .fillna(0)
        )
        balance = (tj.transfer - tj.unlock).cumsum()
        np.testing.assert_allclose(balance, d.earmarked * 100, atol=1e-5, rtol=0)
        z = d[d.i == cut - 1].iloc[0]
        transfers.append(
            (
                NAMES[label],
                len(d),
                z.ridge_nav / z.nav,
                z.nav,
                z.remaining_cents / 100,
                tj.transfer.sum() / 100,
                tj.unlock.sum() / 100,
                balance.iloc[-1] / 100,
            )
        )
    save(
        pd.DataFrame(
            rows,
            columns="arm instrument total_shares prev_close open close previous_value open_value close_value price_error return_error source".split(),
        ),
        "R1_2/valuation_bridge.csv",
    )
    save(
        pd.DataFrame(
            transfers,
            columns="registered_arm days boundary_ridge_weight boundary_nav instruction_at_cut total_transferred total_unlocked ending_earmark".split(),
        ),
        "R1_2/transfer_validation.csv",
    )
    assert (root / "M2_liq_cut/boundary_components.csv").read_bytes() == (
        root / "M2_liq_drift/boundary_components.csv"
    ).read_bytes()


def matched():
    files = sorted((OUT / "P1_1/daily").glob("*.parquet"))
    v = pd.concat([pd.read_parquet(f) for f in files])
    cols = [
        "active",
        "cash",
        "market_beta",
        "industry",
        "style",
        "selection",
        "intraday",
        "unattributed",
        "replication",
        "custody",
        "fees",
    ]
    rows = []
    for a, b in [("M2_liq", "M2"), ("H5_liq_T10", "H5_T10")]:
        x = v[v.arm.isin([a, b])].pivot(
            index=["date", "segment", "method"], columns="arm", values=cols
        )
        z = (x.xs(a, axis=1, level=1) - x.xs(b, axis=1, level=1)).dropna().reset_index()
        np.testing.assert_allclose(z[cols[1:]].sum(axis=1), z.active, atol=1e-10)
        rows.append(z.assign(arm=a, reference=b))
    save(pd.concat(rows), "P1_1/gate_increment.parquet")
    sector = pd.read_parquet(
        OUT / "F0_data/attribution_panel.parquet", columns=["execution_i", "j", "sw_l1"]
    )
    sector = sector.rename(columns={"execution_i": "i"})
    fees = []
    for arm in ARMS:
        for s in [1, 2]:
            rr = pd.read_parquet(book(arm, CAP, s) / "daily.parquet").i.iloc[1:-1]
            o = pd.read_parquet(book(arm, CAP, s) / "orders.parquet")
            o = o[o.i.isin(rr)].merge(sector, how="left", validate="m:1")
            o["currency_fee"] = o.commission + o.stamp + o.transfer
            f = (
                o[o.sw_l1.isin(["银行", "非银金融"])]
                .groupby("i")
                .currency_fee.sum()
                .reindex(rr, fill_value=0)
            )
            fees.append(
                pd.DataFrame(
                    dict(
                        arm=arm,
                        segment=s,
                        date=DAYS[rr],
                        financials_fee_cny=f.to_numpy(),
                    )
                )
            )
    save(pd.concat(fees), "P1_1/financials_fees_all_dates.parquet")
    extra = []
    for arm in ["M2", "M2_liq"]:
        for s in [1, 2]:
            o = pd.read_parquet(relbook(arm, CAP, s) / "same_open.parquet")
            o["mode"] = np.where(o.clearing == "joint", "joint", "split")
            o["external_gross_shares"] = o.external.abs()
            o["external_buys"] = o.external.clip(lower=0)
            o["external_sales"] = -o.external.clip(upper=0)
            o["abs_lot_shares"] = o.lot_shares.abs()
            o["integer_crossable"] = np.floor(o.crossable + 1e-9)
            o["actual_external_orders"] = o.external.ne(0)
            metrics = [
                "external_gross_shares",
                "external_buys",
                "external_sales",
                "abs_lot_shares",
                "lot_cny",
                "actual_external_orders",
                "commission",
                "transfer",
                "stamp",
                "cash_feedback_cny",
                "close_pnl",
            ]
            gr = o.groupby(["direction", "mode"])[metrics].sum().reset_index()
            cross = (
                o[o.clearing == "joint"].groupby("direction").integer_crossable.sum()
            )
            gr["crossable_before_cash_and_lots"] = gr.direction.map(cross)
            extra.append(gr.assign(arm=arm, segment=s))
    save(pd.concat(extra), "P1_2/clearing_totals.csv")


def calendar_details():
    risk0 = pd.read_parquet(OUT / "risk_daily.parquet")
    mm = pd.read_csv(OUT / "monthly.csv")
    rr = risk0[risk0.arm.isin(ARMS)].copy()
    rr["month"] = rr.date.dt.strftime("%Y-%m")
    rr = rr.merge(mm[["arm", "stage", "month"]], validate="m:1")
    comp = pd.concat(
        [pd.read_parquet(f) for f in (OUT / "P1_1/daily").glob("*.parquet")]
    )
    comp["month"] = comp.date.str[:7]
    base = (
        rr.groupby(["arm", "stage", "month"])
        .agg(full_days=("i", "size"), full_active_sum=("active", "sum"))
        .reset_index()
        .rename(columns={"stage": "segment"})
    )
    out = []
    for method, x in comp.groupby("method"):
        summed = (
            x.groupby(["arm", "segment", "month"])
            .agg(covered_days=("i", "size"), covered_active_sum=("active", "sum"))
            .reset_index()
        )
        a = base.merge(summed, how="left", validate="1:1")
        a["unexplained_days"] = a.full_days - a.covered_days.fillna(0)
        a["unexplained_active_sum"] = a.full_active_sum - a.covered_active_sum.fillna(0)
        out.append(a.assign(method=method))
    save(pd.concat(out), "P1_1/monthly_coverage.csv")
    absolute = []
    for arm in ARMS:
        all_days = risk0[risk0.arm == arm].copy()
        complete = rr[rr.arm == arm]
        periods = [
            ("all", all_days),
            ("67_months", complete),
            *[(f"segment_{s}", g) for s, g in all_days.groupby("stage")],
            *[(f"year_{y}", g) for y, g in all_days.groupby(all_days.date.dt.year)],
            *list(complete.groupby("month")),
        ]
        for period, g in periods:
            portfolio = (1 + g.account).prod() - 1
            index_return = (1 + g.benchmark).prod() - 1
            absolute.append(
                dict(
                    arm=arm,
                    period=period,
                    days=len(g),
                    portfolio_net=portfolio,
                    index_total_return=index_return,
                    net_minus_index=portfolio - index_return,
                    annual_arithmetic_active=g.active.mean() * 252,
                    active_IR=ir(g.active),
                )
            )
    save(pd.DataFrame(absolute), "P1_1/absolute_returns.csv")
    geom = pd.read_parquet(OUT / "R1_3/geometry.parquet")
    geom["i"] = DAYS.get_indexer(geom.signal_date) + 1
    windows = []
    turn = []
    for arm in ["M2_liq", "M2_liq_staticQ", "M2_liq_long120", "M2_liq_ood_guard"]:
        for s in [1, 2]:
            g = risk0[(risk0.arm == arm) & (risk0.stage == s)].set_index("i")
            b = risk0[(risk0.arm == "M2_liq") & (risk0.stage == s)].set_index("i")
            for event in geom[geom.state == "OOD"].i:
                if event not in g.index:
                    continue
                window = g.loc[event : event + 4]
                base_window = b.loc[window.index]
                windows.append(
                    dict(
                        arm=arm,
                        segment=s,
                        event=event,
                        date=DAYS[event],
                        days=len(window),
                        net=(1 + window.account).prod() - 1,
                        baseline=(1 + base_window.account).prod() - 1,
                        net_difference=(1 + window.account).prod()
                        - (1 + base_window.account).prod(),
                    )
                )
            path = book(arm, CAP, s)
            leg = (
                pd.read_parquet(relbook(arm, CAP, s) / "leg_daily.parquet")
                .query("leg=='h5'")
                .set_index("i")
                .nav
            )
            t = (
                pd.read_parquet(path / "allocations.parquet")
                .query("phase>=10")
                .merge(
                    pd.read_parquet(path / "orders.parquet")[["i", "j", "price"]],
                    validate="m:1",
                )
            )
            t = (
                t.assign(
                    outside=t.external.abs() * t.price, sleeve=t.flow.abs() * t.price
                )
                .groupby("i")[["outside", "sleeve"]]
                .sum()
                .reindex(g.index, fill_value=0)
            )
            t["month"] = g.date.dt.strftime("%Y-%m")
            t["prior_leg_nav"] = leg.shift(1)
            for month in mm[(mm.arm == arm) & (mm.stage == s)].month:
                z = t[t.month == month]
                initial = z.prior_leg_nav.iloc[0]
                turn.append(
                    (
                        arm,
                        s,
                        month,
                        len(z),
                        z.outside.sum() / initial,
                        z.sleeve.sum() / initial,
                    )
                )
    save(pd.DataFrame(windows), "R1_3/ood_h5_windows.csv")
    save(
        pd.DataFrame(
            turn,
            columns="arm segment month days external_turnover sleeve_turnover".split(),
        ),
        "R1_3/satellite_monthly_turnover.csv",
    )
    # All origin/destination directions, including empty cells, are explicit.
    counts = pd.read_csv(OUT / "R1_1/event_counts.csv")
    keys = ["arm", "segment", "axis", "origin", "destination", "window"]
    states = sorted(set(counts.origin) | set(counts.destination))
    grid = pd.MultiIndex.from_product(
        [ARMS, [1, 2], ["amount", "disp"], states, states, ["1-5", "6-20"]], names=keys
    )
    cnt = (
        counts.set_index(keys).reindex(grid).reset_index().query("origin!=destination")
    )
    for k in ["events", "observed_events", "days", "truncated_events"]:
        cnt[k] = cnt[k].fillna(0).astype(int)
    save(cnt, "R1_1/event_counts.csv")


if __name__ == "__main__":
    boundary(parent.Market("300"))
    matched()
    calendar_details()

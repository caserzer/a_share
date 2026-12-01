from base import *
from stepping import StepBook, compile_book
from transfers import hold_back
import tempfile


def h5_beta(m):
    df = pd.read_parquet(E45 / "followup_r2/results/scores.parquet").dropna(
        subset=["B10"]
    )
    warm = pd.read_parquet(OUT / "M3/warm_scores.parquet")
    df = pd.concat([warm[warm.signal_date < df.signal_date.min()], df])
    grid = target_grid(m, df, "B10", "Pool")[0]
    sh, _ = staggered.replay(
        m,
        grid,
        int(df.entry_idx.min()),
        m.days.get_loc("2026-10-12") + 5,
        FEE["project"],
        orders=False,
    )
    returns = pd.concat(
        [sh.nav.pct_change(), full_index().pct_change(fill_method=None)], axis=1
    ).dropna()
    x, y = returns.iloc[:, 0], returns.iloc[:, 1]
    return x.rolling(60).cov(y) / y.rolling(60).var()


def funded(m):
    beta = h5_beta(m)
    source = E45 / "followup_r2/results"
    pc = pd.read_parquet(source / "IF_market.parquet").set_index(["date", "ts_code"])
    choice = pd.read_csv(source / "IF_choices.csv", parse_dates=["date"]).set_index(
        "date"
    )
    equity = pd.read_parquet(RESULT / "mix_daily.parquet")
    daily = []
    summary = []
    for stage, g in equity.groupby("scope"):
        g = g.set_index("date")
        held = None
        lots = 0
        balance = 3e6
        mark = 0
        final = m.days[m.days.get_loc(g.index[-1]) + 1]
        ref = (
            pd.read_csv(RESULT / "periods.csv")
            .query("fee=='project' and scope==@stage")
            .set_index("arm")
        )
        gr = 1 + ref.loc["Rbuf", "net"]
        gh = 1 + ref.loc["H5_T10", "net"]
        g.loc[final, ["Rbuf", "mix_H5", "H5_T10"]] = [gr, 0.7 * gr + 0.3 * gh, gh]
        for k, day in enumerate(g.index):
            start = balance
            prev = m.days[m.days.get_loc(day) - 1]
            r = choice.loc[day]
            new = r.contract
            nom = max(0.0, beta.at[prev]) * balance
            assert np.isfinite(nom)
            closes = k == len(g) - 1
            target = 0 if closes else int(nom / (300 * r.previous_price))
            if lots:
                balance += lots * 300 * (pc.loc[(day, held), "open"] - mark)
            fee = slip = 0.0

            def trade(sym, delta):
                nonlocal fee, slip, balance
                if not delta:
                    return True
                row = pc.loc[day, sym]
                tick = 0.2
                fill = row.open + np.sign(delta) * tick
                low = row.down_limit
                high = row.up_limit
                if not np.isfinite(low) or not np.isfinite(high):
                    if abs(row.open / row.pre_settle - 1) >= 0.095:
                        return False
                    low = row.pre_settle * 0.9 + tick
                    high = row.pre_settle * 1.1 - tick
                if row.vol <= 0 or fill < low or fill > high:
                    return False
                assert row.trading_fee_rate > 0
                cost = abs(delta) * 300 * fill * row.trading_fee_rate / 10000
                drag = abs(delta) * 300 * tick
                fee += cost
                slip += drag
                balance -= cost + drag
                return True

            if held and held != new and trade(held, -lots):
                lots = 0
                held = None
            if not held or held == new:
                rec = pc.loc[day, new]
                afford = min(target, int(balance / (300 * rec.open)))
                while (
                    afford > 0
                    and afford * 300 * rec.open
                    + abs(afford - lots)
                    * 300
                    * (0.2 + (rec.open + 0.2) * rec.trading_fee_rate / 1e4)
                    > balance
                ):
                    afford -= 1
                if trade(new, afford - lots):
                    lots = afford
                    held = new if afford else None
            if lots:
                rr = pc.loc[day, held]
                mark = rr.open if closes else rr.settle
                balance += lots * 300 * (mark - rr.open)
            actual = lots * 300 * mark
            daily.append(
                dict(
                    stage=stage,
                    date=day,
                    lag_beta=beta.at[prev],
                    target=target,
                    lots=lots,
                    contract=held,
                    fees=fee,
                    slippage=slip,
                    future_balance=balance,
                    unmatched_cny=nom - actual,
                    actual_notional=actual,
                    capital_before=start,
                    control=0.7 * g.loc[day, "Rbuf"] + 0.3 * balance / 3e6,
                    actual_mix=g.loc[day, "mix_H5"],
                    satellite=g.loc[day, "H5_T10"],
                    market=g.loc[day, "market"],
                )
            )
        assert balance > 0 and lots == 0
        d = pd.DataFrame(daily)
        d = d[d.stage == stage].copy()
        changes = (
            d[["control", "actual_mix", "market", "satellite", "future_balance"]]
            .pct_change(fill_method=None)
            .iloc[1:-1]
        )
        x = changes.market
        delta = changes.actual_mix - changes.control
        resid = changes.satellite - changes.future_balance
        summary.append(
            (
                stage,
                len(x),
                d.control.iloc[-1],
                d.actual_mix.iloc[-1],
                delta.mean(),
                np.sqrt(252) * resid.mean() / resid.std(),
                resid.cov(x) / x.var(),
                (d.lots < d.target).sum(),
                d.fees.sum(),
                d.slippage.sum(),
                d.future_balance.min(),
            )
        )
    save("M3/funded_IF.parquet", pd.DataFrame(daily))
    save(
        "M3/funded_IF_summary.csv",
        pd.DataFrame(
            summary,
            columns="stage days end_control end_active mean_daily_difference satellite_residual_IR residual_beta limited_days fees slip min_cash".split(),
        ),
    )


def passive(m):
    # Total-return series contains close only. Cash transferred at one open uses the next fully observable close.
    idx = full_index()
    r = book43.frozen(False)
    grid, k, _ = book43.pack(m, r, r.R)
    a, cut, b = m.days.get_indexer(
        pd.to_datetime(["2021-01-11", "2025-03-03", "2026-10-12"])
    )
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        lib = compile_book(tmp, True, "passive_r")
        for mode in ["drift", "annual", "band", "cut_only"]:
            book = StepBook(lib, m, grid, k, a, 10, True)
            units = 0.0
            cash = 0.3
            pending = 0.0
            incoming = 0.0
            for i in range(a, b + 1):
                t = m.days[i]
                close = idx.loc[t]
                before = incoming
                if incoming < 0:
                    for p in range(10):
                        book.lib.refund(p, -incoming / 0.7 / 10)
                else:
                    cash += incoming
                incoming = 0.0
                v, _, take = hold_back(
                    book, i, b, max(0, pending) / 0.7 if i + 10 <= b else 0.0
                )
                if take > 0:
                    book.lib.refund((i - a) % 10, -take)
                    v[0] -= take
                    incoming = 0.7 * take
                    pending -= incoming
                if pending < 0 and i > a:
                    amount = min(-pending, cash + units * close)
                    cash += units * close
                    units = 0.0
                    cash -= amount
                    incoming = -amount
                    pending += amount
                units += cash / close
                cash = 0.0
                ridge = 0.7 * v[0]
                nav = ridge + units * close + abs(incoming)
                dw = ridge + max(-incoming, 0) - 0.7 * nav
                if dw * pending <= 0:
                    pending = 0.0
                trigger = (
                    (mode == "annual" and i < b and t.year != m.days[i + 1].year)
                    or (mode == "band" and abs(dw / nav) >= 0.05)
                    or (mode == "cut_only" and i + 1 == cut)
                )
                if trigger and abs(pending) < 1e-12:
                    pending = dw
                rows.append(
                    (mode, t, nav, ridge, units * close, incoming, before, pending)
                )
    df = pd.DataFrame(
        rows,
        columns="arm date nav ridge passive in_transit received outstanding".split(),
    )
    save("M4/passive_close_proxy.parquet", df)
    actual = pd.read_parquet(OUT / "M4/daily.parquet")
    seg = pd.read_parquet(RESULT / "mix_daily.parquet")
    oldbook = (
        pd.read_csv(RESULT / "periods.csv")
        .query("fee=='project' and scope in ['seg1','seg2']")
        .pivot(index="scope", columns="arm", values="net")
    )
    old = (1 + 0.7 * oldbook.Rbuf + 0.3 * oldbook.H5_T10).prod()
    summary = (
        actual.groupby("arm")
        .last()[["nav"]]
        .rename(columns={"nav": "continuous"})
        .join(df.groupby("arm").last().nav.rename("passive_proxy"))
    )
    summary["old_reset_reference"] = old
    summary["difference_to_mechanical_reset"] = summary.continuous - old
    save("M4/endpoint_bridge.csv", summary.reset_index())


if __name__ == "__main__":
    m = book43.book(False)
    funded(m)
    passive(m)

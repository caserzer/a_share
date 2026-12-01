from base import *
from stepping import StepBook, compile_book
from industry_data import sectors
import tempfile


def risks():
    m = book43.book(False)
    idx = full_index()
    sector, names = sectors(m.days, m.symbols)
    sc = pd.read_parquet(OUT / "R2/scores.parquet")
    d = pd.read_parquet(OUT / "R2/accounts.parquet")
    estimates = []
    summary = []
    rr = []
    overlap = []
    mp = pd.read_csv(RESULT / "mix_months.csv")
    for stage, st, en in windows(m)[:2]:
        a, b = m.days.get_indexer(pd.to_datetime([st, en]))
        daily = (
            d.query("stage==@stage")
            .pivot(index="date", columns="arm", values="nav")
            .iloc[:-1]
        )
        rets = daily.pct_change().dropna()
        ex = rets.sub(idx.pct_change().reindex(rets.index), axis=0)
        ic = pd.read_csv(OUT / "R2/rank_ic.csv", parse_dates=["date"]).pivot(
            index="date", columns="arm", values="ic"
        )
        for arm in ["exp_Nexp", "roll_Nexp", "decay_Nexp"]:
            for label, mask in [
                ("full", np.ones(len(ex), bool)),
                ("through_2024", ex.index.year <= 2024),
                ("since_2025", ex.index.year >= 2025),
            ]:
                x = rets.loc[mask, arm]
                y = idx.pct_change().reindex(x.index)
                active = x - y
                if not len(x):
                    continue
                rel = ((1 + x) / (1 + y)).cumprod()
                summary.append(
                    (
                        stage,
                        arm,
                        label,
                        len(x),
                        x.cov(y) / y.var(),
                        active.mean() / active.std() * np.sqrt(252),
                        (rel / rel.cummax().clip(lower=1) - 1).min(),
                        ic[arm].reindex(x.index).mean(),
                    )
                )
            # Stock-level sector weights use the actual closing units in the original Rbuf kernel.
            pack = book43.pack(m, sc, sc[arm])
            with tempfile.TemporaryDirectory() as tmp:
                lib = compile_book(tmp, True, "exposure")
                bk = StepBook(lib, m, pack[0], pack[1], a, 10, True)
                for i in range(a, b + 1):
                    val, e = bk.step(i, b)
                    nav, cash, lots = bk.snapshot()
                    j = lots[:, 1].astype(int)
                    mark = m.planes[0 if i == b else 1][i, j]
                    group = np.maximum(sector[i, j], 0)
                    w = np.bincount(
                        group, weights=lots[:, 3] * mark / nav, minlength=len(names)
                    )
                    assert abs(w.sum() + cash.sum() / nav - 1) < 1e-9
                    rr.extend(
                        (stage, m.days[i], arm, names[s], v)
                        for s, v in enumerate(w)
                        if v
                    )
    save(
        "R2/sector_weights.parquet",
        pd.DataFrame(rr, columns="stage date arm industry weight".split()),
    )
    save(
        "R2/risk.csv",
        pd.DataFrame(
            summary,
            columns="stage arm slice days beta IR relative_MDD H10_RankIC".split(),
        ),
    )
    # Daily paired bootstrap on complete months with the original 3-month ordering.
    for exp in ["R2", "M5"]:
        ds = pd.read_parquet(OUT / f"{exp}/accounts.parquet")
        stats = []
        ds = ds[ds.stage.isin(["seg1", "seg2"])]
        groups = (
            [("roll_Nexp", "exp_Nexp"), ("decay_Nexp", "exp_Nexp")]
            if exp == "R2"
            else [("blend", "common_M2"), ("timing", "common_Rbuf")]
        )
        for arm, ref in groups:
            periods = []
            draws = []
            rng = np.random.default_rng(4601)
            for stage, z in ds.groupby("stage"):
                g = (
                    z.pivot(index="date", columns="arm", values="nav")
                    .sort_index()
                    .iloc[:-1]
                )
                rx = g.pct_change().sub(idx.pct_change().reindex(g.index), axis=0)
                p = pd.DataFrame(
                    dict(x=rx[arm], y=rx[ref], xx=rx[arm] ** 2, yy=rx[ref] ** 2)
                ).dropna()
                p["n"] = 1
                mon = p.groupby(p.index.to_period("M")).sum()
                mids = pd.PeriodIndex(mp[mp.stage == stage].month, freq="M")
                t = mon.loc[mids].to_numpy()
                if exp == "R2":
                    dd = ic[arm] - ic[ref]
                    v = (
                        dd.groupby(dd.index.to_period("M"))
                        .agg(["sum", "count"])
                        .reindex(mids)
                        .to_numpy()
                    )
                    t = np.column_stack([t, v])
                n = len(t)
                ix = (
                    rng.integers(n - 2, size=(10000, (n + 2) // 3))[:, :, None]
                    + np.arange(3)
                ).reshape(10000, -1)[:, :n]
                periods.append(t.sum(0))
                draws.append(t[ix].sum(1))

            def metric(v):
                x, y, xx, yy, n = v[:, :5].T
                return np.sqrt(252) * (
                    x / n / np.sqrt((xx - x * x / n) / (n - 1))
                    - y / n / np.sqrt((yy - y * y / n) / (n - 1))
                )

            for label, p, dw in [
                ("all", sum(periods), sum(draws)),
                *[
                    (f"seg{i + 1}", p, dw)
                    for i, (p, dw) in enumerate(zip(periods, draws))
                ],
            ]:
                est = metric(p[None, :])[0]
                lo, hi = np.quantile(metric(dw), [0.025, 0.975])
                stats.append((arm, ref, label, "active_IR", int(p[4]), est, lo, hi))
                if exp == "R2":
                    lo, hi = np.quantile(dw[:, 5] / dw[:, 6], [0.025, 0.975])
                    stats.append(
                        (arm, ref, label, "rank_ic", int(p[6]), p[5] / p[6], lo, hi)
                    )
        save(
            f"{exp}/paired_daily_statistics.csv",
            pd.DataFrame(
                stats, columns="arm reference stage metric n delta lo hi".split()
            ),
        )


def futures():
    d = pd.read_parquet(OUT / "D4/accounts.parquet")
    o = pd.read_parquet(OUT / "D4/futures_orders.parquet")
    spot = pd.read_parquet(book43.PRIVATE / "market.parquet")
    pc = pd.read_parquet(E45 / "followup_r2/results/IF_market.parquet").set_index(
        ["date", "ts_code"]
    )
    choice = pd.read_csv(
        E45 / "followup_r2/results/IF_choices.csv", parse_dates=["date"]
    ).set_index("date")
    days = []
    sumrows = []
    for (scope, mode), g in d.groupby(["scope", "mode"]):
        g = g.sort_values("date").set_index("date")
        prev = g.qty.shift(fill_value=0)
        ref = prev * 300 * (
            spot.close.shift().reindex(g.index) - spot.open.reindex(g.index)
        ) + g.qty * 300 * (spot.open.reindex(g.index) - spot.close.reindex(g.index))
        change = (g.margin.shift() - g.future.shift() - g.transfer).clip(lower=0)
        v = g.overnight_pnl + g.intraday_pnl
        for t, r in g.iterrows():
            c = choice.at[t, "contract"]
            q = pc.loc[t, c]
            days.append(
                (
                    scope,
                    mode,
                    t,
                    c,
                    choice.at[t, "previous_price"],
                    q.open,
                    300,
                    q.open - spot.at[t, "open"],
                    q.settle - spot.at[t, "close"],
                    r.target,
                    r.qty,
                    r.invested,
                    r.nominal_short,
                    r.beta,
                    r.beta * r.stock - r.nominal_short,
                    r.margin_gap,
                    change[t],
                )
            )
        sumrows.append(
            (
                scope,
                mode,
                ref.sum(),
                v.sum(),
                (v - ref).sum(),
                change.gt(0.01).sum(),
                change.max(),
                g.rolled.sum()
                if "rolled" in g
                else len(
                    o[(o.scope == scope) & (o["mode"] == mode) & o.roll].date.unique()
                ),
            )
        )
    a = pd.DataFrame(
        days,
        columns="scope mode date contract previous_price open multiplier open_basis settle_basis target filled invested_IF_stock nominal_short beta residual_nominal closing_gap shortage_at_next_open_pre_reduction".split(),
    )
    save("D4/basis_and_margin.parquet", a)
    save(
        "D4/first_ten.csv",
        a[a.scope.isin(["2022", "2023"]) & a["mode"].eq("dynamic")]
        .groupby("scope")
        .head(10),
    )
    save(
        "D4/hedge_attribution.csv",
        pd.DataFrame(
            sumrows,
            columns="scope mode equivalent_spot actual_IF basis_effect days_short_after_transfer max_short_after_transfer roll_days".split(),
        ),
    )


if __name__ == "__main__":
    futures()
    risks()

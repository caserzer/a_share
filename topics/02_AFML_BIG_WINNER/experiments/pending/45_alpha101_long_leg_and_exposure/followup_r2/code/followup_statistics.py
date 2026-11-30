from env45 import *
from results import sample
from afml_big_winner.backtest import staggered


def account(arm, fee, scope):
    base = RES if (RES / "books" / arm).exists() else OUT
    return pd.read_parquet(base / "books" / arm / fee / f"{scope}.parquet")


def fit_bootstrap(pairs, months):
    # Additive OLS sufficient statistics; resampling a month repeats all its daily pairs.
    x = pairs.market
    y = pairs.stock
    sums = (
        pd.DataFrame(dict(n=1, x=x, y=y, xx=x * x, xy=x * y), index=x.index)
        .groupby(x.index.to_period("M"))
        .sum()
        .loc[pd.PeriodIndex(months, freq="M")]
        .to_numpy()
    )
    rng = np.random.default_rng(4501)
    size = len(sums)
    picked = (
        rng.integers(size - 2, size=(10000, (size + 2) // 3))[:, :, None] + np.arange(3)
    ).reshape(10000, -1)[:, :size]

    def fit(block):
        n, x, y, xx, xy = block.T
        beta = (xy - x * y / n) / (xx - x * x / n)
        return np.column_stack([(y - beta * x) / n, beta])

    return fit(sums[picked].sum(axis=1)), fit(sums.sum(axis=0)[None, :])[0]


def main():
    m = market(False)
    idx = full_index()
    gate = gate_series(m)
    stats = []
    months = []
    ols = []
    arms = [p.name for p in (RES / "books").iterdir()] + ["C1", "state", "equal"]
    for fee in ("paper", "zero", "project"):
        for scope, st, en in windows(m):
            for arm in arms:
                d = account(arm, fee, scope)
                eq = account("equal", fee, scope)
                zero = account(arm, "zero", scope)
                ans = period(
                    d, d.index[0], d.index[-1], eq, zero, idx, pd.Timestamp(en), m.days
                )
                ends = d.index[-1] == pd.Timestamp(en)
                cl = d.iloc[:-1] if ends else d
                rx = idx.pct_change().reindex(cl.index)
                ry = cl.nav.pct_change()
                act = ry - rx
                paired = pd.DataFrame(dict(stock=ry, market=rx)).dropna()
                weak = pd.Series(gate[m.days.get_indexer(d.index)] < 1, index=d.index)
                rweak = paired[weak.reindex(paired.index)]
                ans.update(
                    sharpe=ry.mean() / ry.std() * np.sqrt(252),
                    annual_active=act.mean() * 252,
                    TE=act.std() * np.sqrt(252),
                    IR=act.mean() / act.std() * np.sqrt(252),
                    beta=paired.stock.cov(paired.market) / paired.market.var(),
                    weak_days=weak.sum(),
                    weak_exposure=(1 - d.cash / d.nav)[weak].mean(),
                    weak_funded_seats=(
                        d.held_lots[weak].mean() / 5 if "held_lots" in d else np.nan
                    ),
                    weak_beta=rweak.stock.cov(rweak.market) / rweak.market.var()
                    if len(rweak) > 1
                    else np.nan,
                )
                stats.append(dict(arm=arm, scope=scope, fee=fee, **ans))
                if not scope.startswith("seg"):
                    continue
                mon = monthly(cl, m.days)
                ends_idx = idx.groupby(idx.index.to_period("M")).last()
                bench = ends_idx.pct_change()
                mon["index_net"] = bench.reindex(
                    pd.PeriodIndex(mon.index, freq="M")
                ).to_numpy()
                months.append(mon.reset_index().assign(arm=arm, fee=fee, segment=scope))
                if arm in ("C1", "B10"):
                    draw, point = fit_bootstrap(paired, mon.index)
                    low, hi = np.nanpercentile(draw, [2.5, 97.5], axis=0)
                    ols.append(
                        dict(
                            fee=fee,
                            arm=arm,
                            segment=scope,
                            months=len(mon),
                            alpha=point[0],
                            alpha_lo=low[0],
                            alpha_hi=hi[0],
                            beta=point[1],
                            beta_lo=low[1],
                            beta_hi=hi[1],
                            valid=np.isfinite(draw).all(axis=1).sum(),
                        )
                    )
                    pd.DataFrame(draw, columns=["alpha", "beta"]).to_parquet(
                        RES / f"ols_{fee}_{arm}_{scope}.parquet", index=False
                    )
    pd.DataFrame(stats).to_csv(RES / "periods.csv", index=False)
    pd.DataFrame(ols).to_csv(RES / "ols.csv", index=False)
    panel = pd.concat(months, ignore_index=True)
    panel.to_parquet(RES / "months.parquet")
    summary = []
    daily = []
    comps = [
        ("B11", "E1"),
        ("B00", "E1"),
        ("B01", "B00"),
        ("B11", "B10"),
        ("B10", "B00"),
        ("B11", "B01"),
        ("C1", "index"),
        ("B10", "index"),
        ("B10", "C1"),
        ("fast", "slow"),
        ("fast", "E1"),
        ("fast_explained", "slow"),
        ("fast_strict", "slow"),
        ("defense", "defense_bridge"),
        ("defense", "defense_full"),
    ]
    for fee, g in panel.groupby("fee"):
        wide = g.pivot(index=["segment", "month"], columns="arm", values="net")
        wide["index"] = (
            g.drop_duplicates(["segment", "month"])
            .set_index(["segment", "month"])
            .index_net
        )
        diffs = {a + " - " + b: wide[a] - wide[b] for a, b in comps}
        diffs["B_interaction"] = wide.B11 - wide.B10 - wide.B01 + wide.B00
        for label, diff in diffs.items():
            z = (diff.dropna() * 10000).rename("bp").reset_index()
            best = z.groupby("segment").bp.nlargest(3).index.get_level_values(1)
            z["deleted"] = z.index.isin(best)
            daily.append(z.assign(fee=fee, contrast=label))
            for seg, sub in [("all", z), *z.groupby("segment")]:
                _, lo, hi, _ = sample(sub)
                summary.append(
                    dict(
                        fee=fee,
                        contrast=label,
                        segment=seg,
                        months=len(sub),
                        bp=sub.bp.mean(),
                        lo=lo,
                        hi=hi,
                        trimmed=sub.loc[~sub.deleted, "bp"].mean(),
                        deleted=",".join(sub.loc[sub.deleted, "month"]),
                    )
                )
    pd.concat(daily).to_parquet(RES / "pairs.parquet")
    pd.DataFrame(summary).to_csv(RES / "contrasts.csv", index=False)


def fast():
    m = market(False)
    orig = pd.read_parquet(
        OUT / "scores.parquet",
        columns=["signal_date", "entry_idx", "instrument", "state"],
    )
    grid = target_grid(m, orig, "state", "Pool")[0]
    months = pd.read_parquet(RES / "months.parquet")
    events = []
    matches = []
    bookgrid = []
    triggers = pd.read_csv(
        BASE / "revisions/followup/2/turnover_inputs.csv", parse_dates=["date"]
    ).set_index("date")
    for fee in ("paper", "project", "zero"):
        for scope, st, en in windows(m)[:2]:
            a, b = m.days.get_indexer(pd.to_datetime([st, en]))
            names = months.query("arm=='fast' and segment==@scope and fee==@fee").month
            d = account("fast", fee, scope)
            slow = account("slow", fee, scope)
            valid = d.index.to_period("M").astype(str).isin(names)
            target = (1 - d.cash / d.nav)[valid].mean()
            options = []
            for pct in range(101):
                fixed, _ = staggered.replay(
                    m, grid, a, b, FEE[fee], gate=pct / 100, orders=False
                )
                exposure = (1 - fixed.cash / fixed.nav)[valid].mean()
                options.append((abs(target - exposure), pct, exposure, fixed))
                bookgrid.append((fee, scope, pct, exposure, fixed.nav.iloc[-1] - 1))
            err, pct, exp, control = min(options, key=lambda v: (v[0], v[1]))
            idx = full_index().pct_change().reindex(d.index)
            loss = (
                lambda nav: (-nav.pct_change()[valid & (idx < 0)])
                .clip(lower=0)
                .groupby(lambda t: t.to_period("M"))
                .mean()
                .mean()
            )
            matches.append(
                (
                    fee,
                    scope,
                    pct,
                    target,
                    exp,
                    err,
                    (loss(control.nav) - loss(d.nav)) * 10000,
                    control.nav.iloc[-1] - 1,
                    d.nav.iloc[-1] - 1,
                )
            )
            dates = triggers.index[triggers.observed_95_trigger]
            active = [
                m.days.get_loc(t) + 1
                for t in dates
                if a <= m.days.get_loc(t) + 1 <= b - 5
            ]
            clusters = []
            for i in active:
                if clusters and i < clusters[-1][-1] + 5:
                    clusters[-1].append(i)
                else:
                    clusters.append([i])
            for cl in clusters:
                first, last = cl[0], min(b, cl[-1] + 5)
                rel = (
                    lambda book: book.preopen.iloc[last - a]
                    / book.preopen.iloc[first - a]
                    - 1
                )
                events.append(
                    (
                        fee,
                        scope,
                        m.days[first],
                        m.days[last],
                        len(cl),
                        rel(d),
                        rel(slow),
                        rel(d) - rel(slow),
                    )
                )
    pd.DataFrame(
        matches,
        columns="fee segment matched_pct exposure target_match abs_error downside_saving_bp fixed_net fast_net".split(),
    ).to_csv(RES / "fast_matched.csv", index=False)
    pd.DataFrame(
        events,
        columns="fee segment first_entry last_mark signals fast slow difference".split(),
    ).to_csv(RES / "fast_events.csv", index=False)
    pd.DataFrame(bookgrid, columns="fee segment percent exposure net".split()).to_csv(
        RES / "fixed_grid.csv", index=False
    )


if __name__ == "__main__":
    main()
    fast()

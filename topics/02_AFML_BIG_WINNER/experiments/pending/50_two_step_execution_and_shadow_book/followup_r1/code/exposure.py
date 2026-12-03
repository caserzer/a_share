"""Reconstruct post-open exposure and allocate monthly net P&L to overnight and daytime clocks."""

from runtime50f import OUT, CAP, MODES, np, pd, save, matrix, read_book, load_market


def run():
    m = load_market()
    blocks = []
    monthly = []
    bookmonths = pd.read_csv(OUT / "monthly.csv").set_index(["book", "month"])
    for t in matrix():
        clock, mode, phase, tariff = t
        if tariff != "base":
            continue
        d = read_book(t, "daily").set_index("i")
        sl = read_book(t, "sleeves")
        sl["leg"] = np.where(sl.p < 5, "ridge", "h5")
        sl["owned_cash_and_claims"] = sl.cash + sl.earmark + sl.receivable
        sums = sl.groupby(["i", "leg"])[["owned_cash_and_claims", "stock_value"]].sum()
        pos = read_book(t, "custody")
        pos["leg"] = np.where(pos.p < 5, "ridge", "h5")
        pos["at_open"] = (pos.shares + pos.pending) * m.op[
            pos.i.to_numpy(int), pos.j.to_numpy(int)
        ]
        assert pos.at_open.notna().all()
        sums["end_quantity_at_open"] = (
            pos.groupby(["i", "leg"]).at_open.sum().reindex(sums.index, fill_value=0)
        )
        flows = read_book(t, "flows")
        close = flows.loc[flows.clock.str.contains("close")].copy()
        close["leg"] = np.where(close.p < 5, "ridge", "h5")
        op = m.op[close.i.to_numpy(int), close.j.to_numpy(int)]
        assert np.isfinite(op).all()
        close["net_open_stock_change"] = close.shares * op
        close["undo_close_at_open"] = close.shares * (close.price - op) + close.fee
        close = (
            close.groupby(["i", "leg"])[["net_open_stock_change", "undo_close_at_open"]]
            .sum()
            .reindex(sums.index, fill_value=0)
        )
        sums["open_exposure_CNY"] = (
            sums.end_quantity_at_open - close.net_open_stock_change
        )
        sums["post_open_nav"] = (
            sums.owned_cash_and_claims
            + sums.end_quantity_at_open
            + close.undo_close_at_open
        )
        sums["close_nav"] = sums.owned_cash_and_claims + sums.stock_value
        mon = read_book(t, "corridor").set_index("i")
        k = "_".join(map(str, t))
        for leg, g in sums.reset_index().groupby("leg"):
            g = g.set_index("i").iloc[:-1].copy()
            flow = mon.net_to_ridge_CNY.reindex(g.index) * (1 if leg == "ridge" else -1)
            prev = g.close_nav.shift()
            prev.iloc[0] = CAP * (0.7 if leg == "ridge" else 0.3)
            g["overnight_pnl"] = g.post_open_nav - prev - flow
            g["daytime_pnl"] = g.close_nav - g.post_open_nav
            g["net_flow"] = flow
            g["leg_open_stock_weight"] = g.open_exposure_CNY / g.post_open_nav
            g["month"] = (
                pd.to_datetime(d.loc[g.index, "date"])
                .dt.to_period("M")
                .astype(str)
                .to_numpy()
            )
            g["book"] = k
            g["clock"] = clock
            g["mode"] = mode
            g["phase"] = phase
            g["leg"] = leg
            blocks.append(g.reset_index())
            for mo, v in g.groupby("month"):
                if (k, mo) not in bookmonths.index:
                    continue
                base = d.at[int(v.index.min()) - 1, "nav"]
                night = v.overnight_pnl.sum() / base
                day = v.daytime_pnl.sum() / base
                assert abs(night + day - bookmonths.at[(k, mo), leg]) < 1e-11
                monthly.append(
                    (
                        k,
                        clock,
                        mode,
                        phase,
                        leg,
                        mo,
                        10000 * night,
                        10000 * day,
                        v.leg_open_stock_weight.mean(),
                    )
                )
    folder = OUT / "M1"
    save(pd.concat(blocks, ignore_index=True), folder / "open_close_exposures.parquet")
    x = pd.DataFrame(
        monthly,
        columns="book clock mode phase leg month overnight_bp daytime_bp mean_open_stock_weight".split(),
    )
    save(x, folder / "open_close_monthly.csv")
    parts = []
    for mode in MODES:
        for p in (0, 1):
            g = x.loc[x["mode"].eq(mode) & x.phase.eq(p)]
            for c, b in (
                ("D_nextopen", "D_close"),
                ("D_nextopen", "raw_open"),
                ("C_2step_proxy", "C_2step_strict"),
            ):
                a, ref = [
                    g.loc[g.clock.eq(k)].set_index(["month", "leg"]) for k in (c, b)
                ]
                ds = (
                    a[["overnight_bp", "daytime_bp", "mean_open_stock_weight"]]
                    - ref[["overnight_bp", "daytime_bp", "mean_open_stock_weight"]]
                )
                parts.append(
                    ds.reset_index().assign(
                        mode=mode, phase=p, comparison=c + " - " + b
                    )
                )
    tab = pd.concat(parts, ignore_index=True)
    save(tab, folder / "paired_open_close_months.csv")
    save(
        tab.groupby(["mode", "phase", "comparison", "leg"])[
            ["overnight_bp", "daytime_bp", "mean_open_stock_weight"]
        ]
        .mean()
        .reset_index(),
        folder / "paired_open_close_summary.csv",
    )


if __name__ == "__main__":
    run()

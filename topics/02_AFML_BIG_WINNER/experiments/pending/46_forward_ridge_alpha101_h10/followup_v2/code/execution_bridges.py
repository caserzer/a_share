from base import *
from yuan_inputs import matrices
from stepping import StepBook, compile_book
import tempfile


def normalized_bridge(m):
    """Value the frozen continuous-share inventory using independently sourced raw/factor relatives."""
    src = matrices(m)
    ds = pd.read_parquet(OUT / "sources/adj_factor.parquet")
    adj = (
        ds.pivot(index="date", columns="instrument", values="adj_factor")
        .reindex(index=m.days, columns=m.symbols)
        .to_numpy()
    )
    op, cl = m.planes[:2]
    rawop = src["open"]
    rawcl = src["close"]
    corp_cash = np.zeros_like(op)
    bonus = np.zeros_like(op)
    for evs in src["record"].values():
        for j, e, pay, listed, c, b in evs:
            corp_cash[e, j] += c
            bonus[e, j] += b
    ridge = book43.frozen(False)
    rg, k, _ = book43.pack(m, ridge, ridge.R)
    hg = target_grid(m, pd.read_parquet(RESULT / "scores_h5.parquet"), "score", "Pool")[
        0
    ]
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        rl = compile_book(tmp, True, "rbridge")
        hl = compile_book(tmp, False, "hbridge")
        for stage, st, en in windows(m)[:2]:
            a, b = m.days.get_indexer(pd.to_datetime([st, en]))
            for leg, lib, grid, ks, h in [
                ("Rbuf", rl, rg, k, 10),
                ("H5", hl, hg, 10, 5),
            ]:
                bk = StepBook(lib, m, grid, ks, a, h, leg == "Rbuf")
                prior = np.zeros(m.n)
                for i in range(a, b + 1):
                    v, _ = bk.step(i, b)
                    _, cash, lots = bk.snapshot()
                    post = np.bincount(
                        lots[:, 1].astype(int), weights=lots[:, 3], minlength=m.n
                    )
                    premark = prior * cl[i - 1]
                    openmark = post * op[i]
                    obs = (
                        (~src["halted"][i])
                        & np.isfinite(adj[i] * adj[i - 1] * rawcl[i - 1])
                        & (rawcl[i - 1] > 0)
                    )
                    mask = (prior > 0) & obs
                    postmask = (post > 0) & (~src["halted"][i]) & (rawop[i] > 0)
                    qo = op[i, mask] / cl[i - 1, mask] - 1
                    ro = (
                        rawop[i, mask]
                        * adj[i, mask]
                        / (rawcl[i - 1, mask] * adj[i - 1, mask])
                        - 1
                    )
                    phys = (
                        (1 + bonus[i, mask]) * rawop[i, mask] + corp_cash[i, mask]
                    ) / rawcl[i - 1, mask] - 1
                    qi = cl[i, postmask] / op[i, postmask] - 1
                    ri = rawcl[i, postmask] / rawop[i, postmask] - 1
                    ni = 0.0 if i == b else np.dot(openmark[postmask], ri - qi)
                    rows.append(
                        (
                            leg,
                            stage,
                            m.days[i],
                            v[0],
                            np.sum(premark[mask]),
                            np.nansum(premark[(prior > 0) & ~obs]),
                            np.sum(openmark[postmask]),
                            np.dot(premark[mask], ro - qo) + ni,
                            np.dot(premark[mask], phys - qo) + ni,
                            mask.sum(),
                            ((prior > 0) & ~obs).sum(),
                        )
                    )
                    prior = post
    d = pd.DataFrame(
        rows,
        columns="arm stage date reference_nav covered_prior_value unknown_prior_value covered_new_value factor_pnl_difference gross_cash_bonus_pnl_difference observed_assets missing_assets".split(),
    )
    save("E2a/continuous_share_bridge.parquet", d)
    save(
        "E2a/continuous_share_summary.csv",
        d.groupby(["arm", "stage"])
        .agg(
            days=("date", "size"),
            max_abs_factor_day=("factor_pnl_difference", lambda x: x.abs().max()),
            sum_factor_difference=("factor_pnl_difference", "sum"),
            sum_cash_bonus_difference=("gross_cash_bonus_pnl_difference", "sum"),
            max_unknown_held_value=("unknown_prior_value", "max"),
            days_with_unknown=("missing_assets", lambda x: (x > 0).sum()),
        )
        .reset_index(),
    )


def b3(m):
    g = pd.read_parquet(OUT / "B3/order_diagnostics.parquet")
    h5 = np.full(m.planes[0].shape, np.nan)
    h5[:-5] = m.planes[0][5:] / m.planes[0][:-5] - 1
    grid = target_grid(
        m, pd.read_parquet(RESULT / "scores_h5.parquet"), "score", "Pool"
    )[0]
    i = g.day.to_numpy()
    j = g.stock.to_numpy()
    pool = np.array(
        [
            np.nanmean(h5[k, r[r >= 0]])
            if (r >= 0).any() and np.isfinite(h5[k, r[r >= 0]]).any()
            else np.nan
            for k, r in enumerate(grid)
        ]
    )
    g["h5_excess"] = h5[i, j] - pool[i]
    g["opportunity_signed"] = g.side * g.h5_excess * g.unfilled
    g["external_plan"] = (g.external + g.side * g.unfilled).abs()
    g["executed"] = g.external.abs()
    # Legacy journal stores blocked sell flow as negative; retry means an observed later same-sleeve same-direction external trade.
    retries = []
    tx = g[g.executed > 1e-12].groupby(["stage", "arm", "phase", "stock", "side"])
    for r in g[g.unfilled > 1e-12].itertuples():
        key = (r.stage, r.arm, r.phase, r.stock, r.side)
        future = tx.get_group(key) if key in tx.groups else g.iloc[:0]
        future = future[future.day > r.day].sort_values("day")
        retries.append(
            (
                r.stage,
                r.arm,
                r.date,
                r.instrument,
                r.phase,
                r.side,
                r.limit_state,
                r.unfilled,
                r.h5_excess,
                future.day.iloc[0] - r.day if len(future) else np.nan,
            )
        )
    save(
        "B3/retry_opportunity.csv",
        pd.DataFrame(
            retries,
            columns="stage arm date instrument phase side limit_state blocked h5_excess next_same_side_trade_sessions".split(),
        ),
    )
    keys = ["stage", "arm", "side", "gap_bin", "limit_state"]
    z = (
        g.groupby(keys, dropna=False)
        .agg(
            count=("day", "size"),
            external_plan=("external_plan", "sum"),
            external_filled=("executed", "sum"),
            blocked=("unfilled", "sum"),
            opportunity_signed=("opportunity_signed", "sum"),
            attribution_days=("h5_excess", "count"),
            h5_excess=("h5_excess", "mean"),
        )
        .reset_index()
    )
    z["execution_rate"] = z.external_filled / z.external_plan
    save("B3/execution_groups.csv", z)
    daily = pd.read_parquet(OUT / "B3_B4/daily.parquet")
    summary = []
    for (stage, arm), z in g[g.side > 0].groupby(["stage", "arm"]):
        rows = daily[
            (daily.stage == stage) & (daily.arm == arm) & (daily.tariff == "project")
        ]
        total = z.unfilled.sum()
        s = pd.read_parquet(OUT / f"B3_B4/orders/{stage}_project_{arm}.parquet")
        summary.append(
            (
                stage,
                arm,
                total,
                total / len(rows),
                total / s.target.clip(lower=0).sum(),
                total / z.external_plan.sum(),
            )
        )
    save(
        "B3/blocked_denominators.csv",
        pd.DataFrame(
            summary,
            columns="stage arm blocked_per_initial per_session per_planned_target per_external_buy".split(),
        ),
    )
    st = pd.read_csv(OUT / "B3/stress_months.csv").pivot(
        index=["stage", "month"], columns="arm", values="net"
    )
    save(
        "B3/stress_contrasts.csv",
        pd.DataFrame(
            [
                r
                for k in [10, 30]
                for r in contrasts(
                    "long-short" + str(k),
                    (st["long" + str(k)] - st["short" + str(k)])
                    .rename("delta")
                    .reset_index(),
                )
            ]
        ),
    )


if __name__ == "__main__":
    m = book43.book(False)
    normalized_bridge(m)
    b3(m)

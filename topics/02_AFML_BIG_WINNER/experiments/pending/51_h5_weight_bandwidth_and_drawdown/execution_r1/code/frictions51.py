"""Allocate original buy demand to quote, legal lot, funded submission and settlement gaps."""

from statistics51 import *
import multiprocessing as mp


def measure(key):
    o = ledger(key, "orders")
    b = o[o.clock == "buy_close"].copy()
    plan = b.plan.to_numpy()
    ref = b.reference.to_numpy()
    quoted = b.limit_cents.notna().to_numpy()
    raw = np.floor(plan + 1e-9).astype(int)
    star = stars[b.j.to_numpy()]
    lots = np.where(
        quoted, np.where(star, np.where(raw >= 200, raw, 0), raw // 100 * 100), 0
    )
    submitted = b.submitted.fillna(0).to_numpy()
    assert (submitted <= lots).all() and (b.filled <= submitted).all()
    amounts = dict(
        unquoted_demand_CNY=np.dot(np.where(quoted, 0, plan), ref),
        fractional_and_below_lot_CNY=np.dot(np.where(quoted, plan - lots, 0), ref),
        protection_cap_and_cash_cut_CNY=np.dot(lots - submitted, ref),
        submitted_unfilled_CNY=np.dot(submitted - b.filled, ref),
    )
    assert abs(sum(amounts.values()) - np.dot(plan - b.filled, ref)) < 0.005
    s = ledger(key, "sleeves")
    s = s[s.p >= 5]
    nav = (s.cash + s.receivable + s.stock_value + s.earmark).groupby(s.i).sum()
    fund = ledger(key, "daily").set_index("i").nav
    weight = nav / fund
    return dict(
        measured_key=key,
        **amounts,
        no_quote_orders=(~quoted).sum(),
        fully_lot_blocked_orders=(quoted & (lots == 0) & (plan > 0)).sum(),
        funded_below_legal_orders=(lots > submitted).sum(),
        h5_terminal_weight=weight.iloc[-1],
        h5_max_terminal_included=weight.max(),
        h5_above50_terminal_included=(weight > 0.5).sum(),
    )


def run():
    global stars
    stars = load_market().star
    path = OUT / "grid_metrics.parquet"
    table = pd.read_parquet(path)
    with mp.get_context("fork").Pool(8) as pool:
        cols = pd.DataFrame(
            pool.imap_unordered(measure, table.measured_key.unique(), chunksize=4)
        )
    base = table.drop(columns=[k for k in cols if k != "measured_key" and k in table])
    v = base.merge(cols, on="measured_key", validate="many_to_one")
    assert (
        np.max(
            np.abs(
                v.unsubmitted_buy_CNY
                - v.unquoted_demand_CNY
                - v.fractional_and_below_lot_CNY
                - v.protection_cap_and_cash_cut_CNY
            )
        )
        < 0.005
    )
    temp = path.with_suffix(".tmp")
    v.to_parquet(temp, index=False, compression="zstd")
    os.replace(temp, path)
    v.to_csv(
        OUT / "grid_metrics.csv.gz",
        index=False,
        compression={"method": "gzip", "mtime": 0},
    )
    w = pd.read_csv(OUT / "weekly_widths.csv")
    pd.concat(
        [
            w.assign(
                base_width_pp=b, effective_width_pp=(w.multiplier * b).clip(upper=50)
            )
            for b in range(51)
        ]
    ).to_parquet(
        OUT / "weekly_effective_widths.parquet", index=False, compression="zstd"
    )


if __name__ == "__main__":
    run()

from env45 import *
from followup_statistics import account
from account44 import run_book, kernel
import importlib.util


def main():
    m = market(False)
    f = pd.read_parquet(RES / "scores.parquet")
    f = f[f.signal_date >= "2021-01-08"]
    old = pd.read_parquet(
        OUT / "scores.parquet",
        columns=["signal_date", "instrument", "entry_idx", "state", "C1"],
    )
    audit = []
    for a, b in [("B00", "state"), ("B10", "C1")]:
        full = target_grid(m, f, a, "Pool")[0]
        ref = target_grid(m, old, b, "Pool")[0]
        for scope, start, end in windows(m):
            lo, hi = m.days.get_indexer(pd.to_datetime([start, end]))
            for i in range(lo, hi - 4):
                audit.append(
                    dict(
                        scope=scope,
                        arm=a,
                        day=m.days[i],
                        same_order=np.array_equal(full[i], ref[i]),
                        raw_top10_common=len(set(full[i, :10]) & set(ref[i, :10])),
                    )
                )
    pd.DataFrame(audit).to_csv(RES / "order_bridge.csv", index=False)
    # Additional acceptance cases exercise zero seats on expiry and custom schedules.
    from afml_big_winner.backtest import replay as shared
    from types import SimpleNamespace

    n = 300
    nd = 31
    px = np.ones((nd, n))
    flag = np.ones((nd, n), "u1")
    mk = SimpleNamespace(
        days=pd.date_range("2021-01-01", periods=nd),
        n=n,
        planes=(px, px, flag, flag, np.empty((0, 3), "i4")),
    )
    grid = np.tile(np.arange(n), (nd, 1))
    quota = np.full(nd, 50)
    quota[10] = 0
    quota[11] = 30
    phase = np.arange(nd) % 10
    dd, tr = shared(
        mk, grid, 0, 30, (0, 0), denom=quota, hold=10, sleeves=10, schedule=phase
    )
    assert (
        dd.selected.iloc[10] == 0
        and tr.query("day==10 and phase==0").units.eq(0).all()
        and dd.selected.iloc[11] == 30
    )
    A = shared(mk, grid, 0, 30, (0.001, 0.001))
    B = shared(
        mk,
        grid,
        0,
        30,
        (0.001, 0.001),
        denom=np.full(nd, 10),
        gate=np.ones(nd),
        hold=5,
        sleeves=5,
        buffer=0.15,
        schedule=np.arange(nd) % 5,
    )
    for x, y in zip(A, B):
        pd.testing.assert_frame_equal(x, y, check_exact=True)
    pd.DataFrame(
        {
            "case": [
                "explicit_vs_default",
                "variable_K",
                "H10_ten_sleeves",
                "K_zero_due_exit",
                "K10_three_stocks",
                "top50_buffer",
                "signed_custom_schedule",
            ],
            "passed": True,
        }
    ).to_csv(RES / "executor_extended_checks.csv", index=False)
    holdings = []
    for scope, _, _ in windows(m):

        def targets(arm):
            src = OUT if arm == "C1" else RES
            tr = pd.read_parquet(
                src / "books" / arm / "paper" / f"{scope}_orders.parquet"
            )
            return tr[tr.target > 0].groupby("day").stock.agg(set)

        for arm, ref in [("B00", "E1"), ("B10", "C1")]:
            l, r = targets(arm), targets(ref)
            for i in l.index.intersection(r.index):
                holdings.append(
                    (scope, arm, ref, m.days[i], len(l[i] & r[i]), l[i] == r[i])
                )
    pd.DataFrame(
        holdings, columns="scope arm reference date common identical".split()
    ).to_csv(RES / "target_bridge.csv", index=False)
    # Revalidate inherited ledger against the original, and compare default vs explicit configuration.
    grid = target_grid(m, old, "state", "Top10")
    legacy = []
    for fee in ("paper", "project", "zero"):
        for name, start, end in windows(m):
            d, tr, err = run_book(m, kernel(), grid, (start, end, end), 5, FEE[fee])
            np.testing.assert_allclose(
                d[FIELDS], account("state", fee, name)[FIELDS], atol=1e-10, rtol=0
            )
            legacy.append((fee, name, len(d), err))
    pd.DataFrame(legacy, columns=["fee", "scope", "days", "error"]).to_csv(
        RES / "legacy_parity.csv", index=False
    )
    inputs = BASE / "revisions/followup/2"
    spec = importlib.util.spec_from_file_location(
        "turnover", inputs / "check_turnover.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.HERE = RES
    mod.main()
    assert (RES / "turnover_inputs.csv").read_bytes() == (
        inputs / "turnover_inputs.csv"
    ).read_bytes()
    # Keep per-signal H5 return differences for actual eligible entries.
    trig = pd.read_csv(RES / "turnover_inputs.csv", parse_dates=["date"])
    rebound = []
    for s, st, en in windows(m)[:2]:
        d, slow = account("fast", "paper", s), account("slow", "paper", s)
        for t in trig.loc[trig.observed_95_trigger, "date"]:
            i = m.days.get_loc(t) + 1
            if m.days[i] < pd.Timestamp(st) or m.days[i + 5] > pd.Timestamp(en):
                continue
            e, x = m.days[i], m.days[i + 5]
            rf = d.preopen.at[x] / d.preopen.at[e] - 1
            rs = slow.preopen.at[x] / slow.preopen.at[e] - 1
            rebound.append((s, t, e, x, rf, rs, rf - rs))
    pd.DataFrame(
        rebound, columns="segment signal entry maturity fast slow difference".split()
    ).to_csv(RES / "fast_h5.csv", index=False)
    # Basis levels and roll spread, spot is the price index (return benchmark remains total return).
    hist = pd.read_parquet(RES / "IF_market.parquet").set_index(["date", "ts_code"])
    spot = pd.read_parquet(next(BASE.parent.glob("36_*/private/market.parquet")))
    contract = pd.read_csv(RES / "IF_choices.csv", parse_dates=["date"])
    rows = []
    for row in contract.itertuples():
        v = hist.loc[row.date, row.contract]
        t = row.date
        inferred = [
            np.floor(v.pre_settle * 1.1 * 5 + 1.0e-8) / 5,
            np.ceil(v.pre_settle * 0.9 * 5 - 1.0e-8) / 5,
        ]
        if not pd.isna(v.up_limit):
            np.testing.assert_allclose([v.up_limit, v.down_limit], inferred, atol=1e-7)
        rows.append(
            (
                t,
                row.contract,
                v.open - spot.open[t],
                v.settle - spot.close[t],
                inferred[0],
                inferred[1],
                pd.isna(v.up_limit),
            )
        )
    pd.DataFrame(
        rows,
        columns="date contract open_basis settle_minus_spot upper lower reconstructed".split(),
    ).to_csv(RES / "hedge_basis.csv", index=False)
    stats = []
    theory = []
    betas = pd.read_parquet(RES / "hedge_beta.parquet")
    index = full_index()
    for fee in ("paper", "project", "zero"):
        b = betas.query("fee==@fee")
        for scope, start, end in windows(m):
            d = account("C1", fee, scope).iloc[:-1]
            # Independent stock cash reset; first paired return starts at first common close.
            x = d.nav.pct_change() - b.beta_lag.reindex(d.index).clip(
                lower=0
            ) * index.pct_change().reindex(d.index)
            path = (1 + x.dropna()).cumprod()
            theory.append(
                (
                    scope,
                    fee,
                    len(path),
                    path.iloc[-1] - 1,
                    (path / path.cummax().clip(lower=1) - 1).min(),
                )
            )
        for scope, start, end in [
            ("seg1", "2024-09-23", "2024-10-10"),
            ("2025", "2025-01-02", "2025-12-31"),
        ]:
            for mode in ("dynamic", "isolated", "unhedged"):
                d = pd.read_parquet(RES / "hedge" / fee / mode / f"{scope}.parquet")
                sub = d.loc[start:end]
                pos = d.index.get_loc(sub.index[0])
                initial = d.nav.iloc[pos - 1] if pos else 1.0
                stats.append(
                    (
                        fee,
                        scope,
                        mode,
                        sub.index[0],
                        sub.index[-1],
                        sub.nav.iloc[-1] / initial - 1,
                        sub.margin_gap.max(),
                        sub.transfer.clip(lower=0).sum(),
                        sub.forced_reduce.sum(),
                        sub.future_ratio.min(),
                    )
                )
    pd.DataFrame(
        stats,
        columns="fee scope mode start end net max_gap inflows open_margin_shortfall_days min_future_fraction".split(),
    ).to_csv(RES / "hedge_stress.csv", index=False)
    pd.DataFrame(theory, columns="scope fee common_intervals net dd".split()).to_csv(
        RES / "hedge_theory.csv", index=False
    )
    sample = (
        betas.query("fee=='paper'")
        .loc[:"2021-01-08", ["stock", "market"]]
        .dropna()
        .tail(60)
    )
    assert len(sample) == 60
    sample.to_csv(RES / "warmup_60.csv")


if __name__ == "__main__":
    main()

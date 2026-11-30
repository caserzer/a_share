from env45 import *
from afml_big_winner.backtest import staggered
from types import SimpleNamespace
import renew


def check(df, tr, m, a, b):
    pos = tr.day.to_numpy(int) - a
    idx = tr.stock.to_numpy(int)
    delta = np.zeros((len(df), m.n))
    np.add.at(delta, (pos, idx), tr.units - tr.old_units)
    cash = 1 - np.bincount(pos, weights=tr.flow + tr.fee, minlength=len(df)).cumsum()
    mark = m.planes[1][a : a + len(df)].copy()
    if len(df) == b - a + 1:
        mark[-1] = m.planes[0][b]
    units = delta.cumsum(axis=0)
    assert np.isfinite(mark[np.abs(units) > 1e-14]).all()
    err = max(
        abs(df.cash - cash).max(),
        abs(df.nav - cash - (units * np.nan_to_num(mark)).sum(axis=1)).max(),
    )
    assert err < 1e-8
    return err


def accept():
    # Reuse the nine frozen scenarios with their original two-seat target budgets.
    def adapter(lib, m, ids, a, b, gate, ret, fee):
        k = (ids >= 0).sum(axis=1)
        d, tr = staggered.replay(m, ids, a, b, fee, denom=k, gate=gate, buffer=ret)
        return d, tr, check(d, tr, m, a, b)

    renew.run = adapter
    renew.OUT = RES
    renew.acceptance(None)
    n = 300
    days = 31
    price = np.ones((days, n))
    avail = np.ones((days, n), "u1")
    m = SimpleNamespace(
        n=n,
        days=pd.date_range("2021-01-01", periods=days),
        planes=(price, price, avail, avail, np.empty((0, 3), "i4")),
    )
    ids = np.tile(np.arange(n), (days, 1))
    ids[0, 3:] = -1
    k = np.full(days, 50)
    k[0] = 10
    k[1] = 0
    k[2] = 30
    ids[10, :51] = np.roll(ids[10, :51], 1)
    d, tr = staggered.replay(m, ids, 0, 30, (0, 0), hold=10, sleeves=10, denom=k)
    np.testing.assert_allclose(d.cash.iloc[0], 0.97)
    np.testing.assert_allclose(d.empty_budget.iloc[0], 0.07)
    assert (
        tr.query("day==0").due.eq(10).all()
        and tr.query("day==1").empty
        and d.selected.iloc[2] == 30
        and d.selected.iloc[3] == 50
    )
    # A previous holding now at rank 50 survives; rank 51 falls out.
    probe = np.tile(np.arange(n), (days, 1))
    probe[10, :51] = np.roll(probe[10, :51], 1)
    d2, t2 = staggered.replay(m, probe, 0, 30, (0, 0), hold=10, sleeves=10, denom=50)
    assert set(t2.query("day==10 and phase==0 and target>0").stock) == set(
        probe[10, :50]
    )
    check(d, tr, m, 0, 30)
    check(d2, t2, m, 0, 30)


def build():
    accept()
    m = market(False)
    f = pd.read_parquet(RES / "scores.parquet")
    f = f[f.signal_date >= "2021-01-08"]
    orig = pd.read_parquet(
        OUT / "scores.parquet",
        columns=["signal_date", "instrument", "entry_idx", "state", "C1"],
    )
    inputs = pd.read_csv(
        BASE / "revisions/followup/2/turnover_inputs.csv",
        index_col="date",
        parse_dates=True,
    )
    slow = gate_series(m)
    gates = {"slow": slow}
    for col, key in [
        ("observed_95_trigger", "fast"),
        ("all_finite_trigger", "fast_strict"),
        ("fully_explained_trigger", "fast_explained"),
    ]:
        signal = inputs[col].reindex(m.days, fill_value=False)
        gates[key] = np.where(
            signal.rolling(5, min_periods=1).max().shift(fill_value=0).astype(bool),
            1.0,
            slow,
        )
    pd.DataFrame(gates, index=m.days).to_parquet(RES / "gates.parquet")
    grid = target_grid(m, orig, "state", "Pool")[0]
    arms = {k: (grid, v, 0.15) for k, v in gates.items()}
    arms.update(E1=(grid, 1.0, 0.15), exact=(grid, 1.0, 0.0))
    for name in ["B00", "B01", "B10", "B11"]:
        arms[name] = (target_grid(m, f, name, "Pool")[0], 1.0, 0.15)
    coverage = []
    for arm, (ids, gate, buffer) in arms.items():
        for fee in ("paper", "zero", "project"):
            for scope, st, en in windows(m):
                a, b = m.days.get_indexer(pd.to_datetime([st, en]))
                d, tr = staggered.replay(
                    m, ids, a, b, FEE[fee], gate=gate, buffer=buffer
                )
                err = check(d, tr, m, a, b)
                if arm in ("E1", "exact"):
                    src = OUT / "books" / ("E1" if arm == "E1" else "E_ref") / fee
                    pd.testing.assert_frame_equal(
                        d[FIELDS],
                        pd.read_parquet(src / f"{scope}.parquet"),
                        check_exact=True,
                    )
                    pd.testing.assert_frame_equal(
                        tr.reset_index(drop=True),
                        pd.read_parquet(src / f"{scope}_orders.parquet").reset_index(
                            drop=True
                        ),
                        check_exact=True,
                    )
                dest = RES / "books" / arm / fee
                dest.mkdir(parents=True, exist_ok=True)
                d.to_parquet(dest / f"{scope}.parquet")
                tr.to_parquet(dest / f"{scope}_orders.parquet", index=False)
                coverage.append(
                    dict(
                        arm=arm,
                        fee=fee,
                        scope=scope,
                        days=len(d),
                        expected=b - a + 1,
                        error=err,
                    )
                )
        print(arm, flush=True)
    pd.DataFrame(coverage).to_csv(RES / "execution_checks.csv", index=False)


if __name__ == "__main__":
    build()

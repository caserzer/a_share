from base import *
from scores46 import neighbors
from signal_engine import panel


def warm_scores():
    # Refit the two earlier quarters from mature observations with exactly the EP46 transform.
    frame, cols = panel("alpha101", "300", 5)
    ic = pd.read_parquet(
        E44 / "outputs/signals/alpha101/h5/daily_training_factor_ic.parquet"
    )[cols]
    days = ic.index
    states = (
        pd.read_parquet(E44 / "outputs/features/r78/states.parquet")
        .iloc[:, :4]
        .reindex(days)
        .to_numpy()
    )
    m = frame.groupby("signal_date").m5.first().reindex(days)
    good = ic.notna().any(axis=1).to_numpy()
    support = (days >= "2018-04-23") & np.isfinite(states).all(1)
    v = ic.to_numpy()
    rows = []
    for q in pd.period_range("2020Q3", "2021Q1", freq="Q"):
        cut = q.start_time
        mature = m.lt(cut) & good
        direction = ic.loc[mature].mean().to_numpy()
        avail = np.flatnonzero(np.isfinite(direction))
        cand = avail[np.argsort(-abs(direction[avail]), kind="stable")[:40]]
        g = (
            frame[frame.signal_date < min(q.end_time, pd.Timestamp("2021-01-12"))]
            .copy()
            .reset_index(drop=True)
        )
        y = g.groupby("signal_date").h5
        target = y.rank() / (y.transform("count") + 1) - 0.5
        x = g[np.asarray(cols)[cand]].to_numpy(float)
        z = np.empty_like(x, dtype="f4")
        for ids in g.groupby("signal_date").indices.values():
            a = x[ids]
            a = np.clip(a, *np.nanquantile(a, [0.01, 0.99], axis=0))
            sd = np.nanstd(a, axis=0, ddof=1)
            z[ids] = np.nan_to_num(
                (a - np.nanmean(a, axis=0)) / np.where(sd > 0, sd, np.nan)
            )
        fit = g.m5.lt(cut) & target.notna()
        xx = z[fit].astype(float)
        mu = xx.mean(0)
        xx -= mu
        yy = target[fit].to_numpy()
        ym = yy.mean()
        coef = np.linalg.solve(xx.T @ xx + 10 * np.eye(len(cand)), xx.T @ (yy - ym))
        hist = states[mature & support]
        sd = hist.std(0)
        vec = (states - hist.mean(0)) / np.where(sd > 1e-12, sd, 1)
        for t, ids in g.groupby("signal_date").indices.items():
            if t < max(cut, pd.Timestamp("2020-08-03")):
                continue
            j = days.get_loc(t)
            domain = np.flatnonzero(m.le(t) & good)[-60:]
            chosen = neighbors(vec, j, domain[support[domain]])
            sel = (
                np.arange(10)
                if not len(chosen)
                else np.sort(
                    np.argsort(
                        -np.nan_to_num(
                            np.nanmean(v[np.ix_(chosen, cand)], 0)
                            * np.sign(direction[cand]),
                            nan=-np.inf,
                        ),
                        kind="stable",
                    )[:10]
                )
            )
            rows.append(
                g.iloc[ids][["signal_date", "instrument", "entry_idx"]].assign(
                    B10=(z[ids] - mu)[:, sel] @ coef[sel] + ym
                )
            )
    out = pd.concat(rows)
    save("M3/warm_scores.parquet", out)
    return out

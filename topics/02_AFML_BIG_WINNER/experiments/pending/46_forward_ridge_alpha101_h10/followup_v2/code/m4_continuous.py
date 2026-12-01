from base import *
from stepping import StepBook, compile_book
from transfers import hold_back
import tempfile


def preflight(m, books, grids, start, cut, end):
    for i in range(start, cut):
        for book in books:
            book.step(i, end)
    marks = {}
    ids = set()
    for name, book, w, grid, limit in zip(
        ["Rbuf", "H5"], books, [0.7, 0.3], grids, [None, 10]
    ):
        nav, cash, lots = book.snapshot()
        for ph, j, due, u in lots:
            marks[name, int(j)] = marks.get((name, int(j)), 0) + u * w
            ids.add(int(j))
        if limit is None:
            limit = int(np.ceil(1.35 * book.seats[cut]))
        else:
            limit = max(limit, int(np.ceil(0.15 * (grid[cut] >= 0).sum())))
        ids.update(int(j) for j in grid[cut, :limit] if j >= 0)
    for a, b, _ in m.planes[-1]:
        if a in ids:
            ids.add(int(b))
    raw = pd.read_parquet(OUT / "sources/daily.parquet").set_index(
        ["date", "instrument"]
    )
    factor = (
        pd.read_parquet(OUT / "sources/adj_factor.parquet")
        .set_index(["date", "instrument"])
        .adj_factor
    )
    acts = pd.read_parquet(OUT / "sources/dividend.parquet")
    archive = {
        k: pd.read_parquet(book43.PRIVATE / (k + ".parquet"))
        for k in ["open", "high", "low", "close", "qfq_open", "qfq_close"]
    }
    dates = m.days[cut - 3 : cut + 4]
    rows = []
    bridges = []
    passed = True
    for j in sorted(ids):
        sym = m.symbols[j]
        rat = []
        comp = []
        for dt in dates:
            amt = raw.loc[(dt, sym)] if (dt, sym) in raw.index else None
            adj = factor.get((dt, sym), np.nan)
            ar = {k: v.at[dt, sym] for k, v in archive.items()}
            src_diff = (
                max(abs(ar[k] - amt[k]) for k in ["open", "high", "low", "close"])
                if amt is not None
                else np.nan
            )
            ratio = (
                ar["qfq_close"] / (amt.close * adj)
                if amt is not None and adj > 0
                else np.nan
            )
            if np.isfinite(ratio):
                rat.append(ratio)
            comp.append(
                dict(
                    date=dt,
                    instrument=sym,
                    archive_open=ar["open"],
                    archive_close=ar["close"],
                    source_open=amt.open if amt is not None else np.nan,
                    source_close=amt.close if amt is not None else np.nan,
                    source_preclose=amt.pre_close if amt is not None else np.nan,
                    source_adj=adj,
                    qfq_ratio=ratio,
                    ohlc_error=src_diff,
                    action_count=(
                        (acts.instrument == sym)
                        & (acts.ex_date == dt.strftime("%Y%m%d"))
                        & (acts.div_proc == "实施")
                    ).sum(),
                    buy=bool(m.planes[2][m.days.get_loc(dt), j]),
                    sell=bool(m.planes[3][m.days.get_loc(dt), j]),
                )
            )
        t0, t1 = m.days[cut - 1 : cut + 1]
        v0 = m.planes[1][cut - 1, j]
        op = m.planes[0][cut, j]
        cl = m.planes[1][cut, j]
        both = (t0, sym) in raw.index and (t1, sym) in raw.index
        if both:
            p0 = raw.loc[t0, sym]
            p1 = raw.loc[t1, sym]
            econ_o = p1.open / p1.pre_close
            econ_c = p1.close / p1.pre_close
            maxerr = max(abs(v0 * econ_o - op), abs(v0 * econ_c - cl)) / v0
            # Tick rounding is allowed only on source price precision, never on missing held marks.
            ok = (
                maxerr <= 0.00011
                and all(
                    r["ohlc_error"] == 0 for r in comp if np.isfinite(r["ohlc_error"])
                )
                and max(rat) / min(rat) - 1 <= 0.00022
            )
        else:
            ok = (
                not m.planes[2][cut, j]
                and not m.planes[3][cut, j]
                and op == v0 == cl
                and not any(r["action_count"] for r in comp)
            )
            maxerr = np.nan
        passed &= bool(ok)
        for r in comp:
            r.update(pass_bridge=ok, return_error=maxerr)
        rows += comp
        for name in ["Rbuf", "H5"]:
            u = marks.get((name, j), 0.0)
            bridges.append((name, sym, u, u * v0, u * op, u * cl, maxerr, ok))
    save("M4/preflight.parquet", pd.DataFrame(rows))
    save(
        "M4/no_trade_bridge.csv",
        pd.DataFrame(
            bridges,
            columns="leg instrument units prior_close capital_open capital_close return_residual valid".split(),
        ),
    )
    return passed


def run():
    m = book43.book(False)
    r = book43.frozen(False)
    rr, k, _ = book43.pack(m, r, r.R)
    hh = target_grid(m, pd.read_parquet(RESULT / "scores_h5.parquet"), "score", "Pool")[
        0
    ]
    a, cut, b = m.days.get_indexer(
        pd.to_datetime(["2021-01-11", "2025-03-03", "2026-10-12"])
    )
    rows = []
    journal = []
    with tempfile.TemporaryDirectory() as tmp:
        libs = [compile_book(tmp, True, "R"), compile_book(tmp, False, "H")]

        def init():
            return [
                StepBook(libs[0], m, rr, k, a, 10, True),
                StepBook(libs[1], m, hh, 10, a, 5),
            ]

        ok = preflight(m, init(), [rr, hh], a, cut, b)
        hard = b if ok else cut - 1
        for variant in ["drift", "annual", "band", "cut_only"]:
            books = init()
            weights = np.array([0.7, 0.3])
            pending = 0.0
            inflight = None
            legs = weights.copy()
            trigger = False
            for i in range(a, hard + 1):
                t = m.days[i]
                before = legs.sum() + (inflight[1] if inflight else 0.0)
                arrived = 0.0
                if inflight:
                    dest, arrived = inflight
                    for p in range(books[dest].h):
                        books[dest].lib.refund(
                            p, arrived / weights[dest] / books[dest].h
                        )
                    inflight = None
                req = pending
                retained = 0.0
                fee = 0.0
                turn = 0.0
                cash = 0.0
                for j, bk in enumerate(books):
                    takes = (j == 0 and pending > 0) or (j == 1 and pending < 0)
                    v, e, amount = hold_back(
                        bk,
                        i,
                        b,
                        abs(pending) / weights[j] if takes and i + bk.h <= b else 0.0,
                    )
                    if amount > 0:
                        p = (i - a) % bk.h
                        bk.lib.refund(p, -amount)
                        v[0] -= amount
                        v[1] -= amount
                        retained = amount * weights[j]
                        pending -= retained * (1 if j == 0 else -1)
                        inflight = (1 - j, retained)
                    legs[j] = v[0] * weights[j]
                    cash += v[1] * weights[j]
                    fee += v[2] * weights[j]
                    turn += weights[j] * (v[4] + v[5])
                transit = inflight[1] if inflight else 0.0
                nav = legs.sum() + transit
                attributed = legs[0] + (transit if inflight and inflight[0] == 0 else 0)
                ratio = attributed / nav
                dev = attributed - 0.7 * nav
                if pending * dev <= 0:
                    pending = 0.0
                annual = i + 1 <= hard and t.year != m.days[i + 1].year
                trigger = (
                    (variant == "annual" and annual)
                    or (variant == "band" and (ratio <= 0.65 or ratio >= 0.75))
                    or (variant == "cut_only" and i + 1 == cut)
                )
                if trigger and abs(pending) < 1e-12:
                    pending = dev
                rows.append(
                    (
                        variant,
                        t,
                        nav,
                        legs[0],
                        legs[1],
                        ratio,
                        req,
                        retained,
                        transit,
                        arrived,
                        pending,
                        fee,
                        turn,
                        cash,
                        ok,
                        before,
                    )
                )
                if inflight:
                    dest, amt = inflight
                    for p in range(books[dest].h):
                        journal.append((variant, t, dest, p, amt / books[dest].h))
    d = pd.DataFrame(
        rows,
        columns="arm date nav ridge H5 weight outstanding_open withheld in_transit arrived outstanding_close fee turnover cash bridge_pass prior_nav".split(),
    )
    save("M4/daily.parquet", d)
    save(
        "M4/earmarked.parquet",
        pd.DataFrame(journal, columns="arm sent_date recipient phase amount".split()),
    )
    index = full_index()
    ms = []
    metrics = []
    for arm, g in d.groupby("arm"):
        g = g.set_index("date")
        close = g.iloc[:-1] if ok else g
        v = close.nav.pct_change().dropna()
        x = index.pct_change().reindex(v.index)
        rel = close.nav / index.reindex(close.index)
        metrics.append(
            (
                arm,
                len(g),
                g.index[-1],
                g.nav.iloc[-1] - 1,
                (v - x).mean() / (v - x).std() * np.sqrt(252),
                (rel / rel.cummax() - 1).min(),
                g.withheld.sum(),
                g.fee.sum(),
            )
        )
        ms.append(
            monthly(close.assign(buy=close.turnover, sell=0, crossed=0), m.days)
            .reset_index()
            .assign(arm=arm)
        )
    mo = pd.concat(ms)
    save("M4/months.csv", mo)
    save(
        "M4/summary.csv",
        pd.DataFrame(
            metrics, columns="arm days last net IR relative_MDD transfer fee".split()
        ),
    )
    p = mo.pivot(index="month", columns="arm", values="net")
    stats = []
    for col in p:
        g = (p[col] - p.drift).rename("delta").reset_index()
        for stage in [
            np.repeat("continuous", len(g)),
            np.where(g.month < "2025-03", "seg1", "seg2"),
        ]:
            stats += contrasts(col, g.assign(stage=stage))
    save("M4/contrasts.csv", pd.DataFrame(stats))


if __name__ == "__main__":
    run()

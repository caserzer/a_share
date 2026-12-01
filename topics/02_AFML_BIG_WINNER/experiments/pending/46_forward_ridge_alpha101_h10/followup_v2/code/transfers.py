from base import *


def hold_back(book, i, end, request):
    """Withhold available cash from the active phase, cancelling only net additions at this open."""
    phase = (i - book.start) % book.h
    v, e = book.step(i, end)
    nav, cash, lots = book.snapshot()
    if request <= 0:
        return v, e, 0.0
    # Only the active sleeve participates. Selling or shrinking renewed inventory is prohibited.
    positive = (e[:, 0] == phase) & (e[:, 2] > 0)
    free = max(0.0, cash[phase])
    if request > free and positive.any():
        old = e.copy()
        cancel = min(1.0, (request - free) / e[positive, 2].sum())
        e[positive, 2] *= 1 - cancel
        for rr, now in zip(old[positive], e[positive]):
            _, sym, before = rr[:3]
            ix = (lots[:, 0] == phase) & (lots[:, 1] == sym)
            if not ix.any():
                raise ValueError("missing purchased lot")
            lots[ix, 3] -= (before - now[2]) / book.m.planes[0][i, int(sym)]
        lots = lots[lots[:, 3] > 1e-15]
        flows = e[:, 2]
        ids = e[:, 1].astype(int)
        buy = np.bincount(ids, weights=flows.clip(0), minlength=book.m.n)
        sell = np.bincount(ids, weights=(-flows).clip(0), minlength=book.m.n)
        gross = np.where(flows >= 0, buy[ids], sell[ids])
        cross = np.minimum(buy, sell)
        e[:, 3] = flows * (
            1 - np.divide(cross[ids], gross, out=np.zeros(len(e)), where=gross > 0)
        )
        e[:, 4] = np.where(e[:, 3] > 0, 0.001 * e[:, 3], -0.002 * e[:, 3])
        delta = np.bincount(
            e[:, 0].astype(int),
            weights=(old[:, 2] + old[:, 4] - e[:, 2] - e[:, 4]),
            minlength=book.h,
        )
        cash += delta
        mark = book.m.planes[0 if i == end else 1][i]
        nav = cash.sum() + np.sum(lots[:, 3] * mark[lots[:, 1].astype(int)])
        v[:6] = [
            nav,
            cash.sum(),
            e[:, 4].sum(),
            cross.sum(),
            e[:, 3].clip(0).sum(),
            (-e[:, 3]).clip(0).sum(),
        ]
        book.restore((nav, cash, lots))
    return v, e, min(request, max(0.0, cash[phase]))


def split_cent(amount, balances):
    raw = amount * balances / balances.sum()
    out = np.floor(raw).astype("int64")
    order = np.argsort(-(raw - out), kind="stable")
    out[order[: int(amount - out.sum())]] += 1
    return out


def d4():
    from stepping import StepBook, compile_book
    import hedge_book as upstream
    from types import FunctionType
    import tempfile

    m = book43.book(False)
    r = book43.frozen(False)
    packed = book43.pack(m, r, r.R)
    a = m.days.get_loc("2020-01-02")
    b = m.days.get_loc("2026-10-12")
    sh = book43.mode_run(m, packed, (a, b + 6, b + 1), 1)
    idx = full_index()
    sample = (
        pd.concat(
            [
                sh.nav.pct_change().rename("stock"),
                idx.pct_change(fill_method=None).reindex(sh.index).rename("market"),
            ],
            axis=1,
        )
        .dropna()
        .iloc[10:]
    )
    beta = sample.stock.rolling(60).cov(sample.market) / sample.market.rolling(60).var()
    # Extend past the earliest original segment with the same fully seasoned shadow book.
    save("D4/shadow.parquet", sample.assign(beta=beta).reset_index())
    pc = pd.read_parquet(E45 / "followup_r2/results/IF_market.parquet")
    records = {(row.date, row.ts_code): row for row in pc.itertuples()}
    choice = pd.read_csv(
        E45 / "followup_r2/results/IF_choices.csv", parse_dates=["date"]
    )
    choices = {
        row.date: (row.contract, row.previous_price) for row in choice.itertuples()
    }
    all_d = []
    all_o = []
    moves = []
    warm = []
    metrics = []
    restart = []
    scale = 8e6
    with tempfile.TemporaryDirectory() as tmp:
        lib = compile_book(tmp, True, "rbuf_IF")
        for scope, start, end in windows(m):
            start = pd.Timestamp(start)
            end = pd.Timestamp(end)
            if scope in ("2022", "2023"):
                pairs = sample.loc[: m.days[m.days.get_loc(start) - 1]].tail(60)
                assert len(pairs) == 60
                warm.append(pairs.reset_index().assign(scope=scope, first_open=start))
            for mode in ["unhedged", "isolated", "dynamic"]:

                class Equity:
                    def __init__(self, *args):
                        self.journal = []
                        self.book = StepBook(
                            lib,
                            m,
                            packed[0],
                            packed[1],
                            m.days.get_loc(start),
                            10,
                            True,
                        )
                        self.cash = self.book.snapshot()[1] * scale
                        self.i = m.days.get_loc(start)
                        self.earmarked = np.zeros(10)

                    def move(self, need):
                        cash = self.book.snapshot()[1] * scale
                        if need > 0:
                            balances = np.floor(
                                np.maximum(0.0, cash - self.earmarked) * 100
                            ).astype("int64")
                            value = min(int(need * 100), balances.sum())
                            chunks = (
                                split_cent(value, balances) / 100
                                if value
                                else np.zeros(10)
                            )
                        else:
                            value = int(round(-need * 100))
                            chunks = -split_cent(value, np.ones(10)) / 100
                            self.earmarked -= chunks
                        for p in np.flatnonzero(chunks):
                            self.book.lib.refund(int(p), -chunks[p] / scale)
                            moves.append(
                                (
                                    scope,
                                    mode,
                                    m.days[self.i],
                                    p,
                                    chunks[p],
                                    self.earmarked[p],
                                    (p - (self.i - self.book.start) % 10) % 10,
                                )
                            )
                        return chunks.sum()

                    def step(self, i, a, b, retain):
                        phase = (i - a) % 10
                        self.earmarked[phase] = 0
                        if i == a + 30 and mode == "unhedged":
                            snap = self.book.snapshot()
                            vv, ee = self.book.step(i, b)
                            self.book.restore(snap)
                            v2, e2 = self.book.step(i, b)
                            np.testing.assert_array_equal(vv, v2)
                            np.testing.assert_array_equal(ee, e2)
                            self.book.restore(snap)
                            restart.append((scope, m.days[i], len(ee)))
                        v, e, retained = hold_back(
                            self.book, i, b, max(0, retain) / scale
                        )
                        # This cash can be transferred no earlier than tomorrow's opening.
                        if retained:
                            moves.append(
                                (
                                    scope,
                                    mode,
                                    m.days[i],
                                    phase,
                                    0.0,
                                    retained * scale,
                                    1,
                                )
                            )
                        self.cash = self.book.snapshot()[1] * scale
                        self.i = i + 1
                        return (
                            v[0] * scale,
                            (v[0] - v[1]) * scale,
                            v[2] * scale,
                            (v[4] + v[5]) * scale,
                        )

                replay = FunctionType(
                    upstream.run.__code__, dict(upstream.run.__globals__, Equity=Equity)
                )
                d, o, _ = replay(
                    m,
                    None,
                    records,
                    choices,
                    beta,
                    (scope, start, end),
                    "project",
                    mode,
                )
                ref = pd.read_parquet(RESULT / f"books/Rbuf/project/{scope}.parquet")
                if mode == "unhedged":
                    np.testing.assert_allclose(
                        d.nav, 0.8 * ref.nav + 0.2, rtol=0, atol=1e-8
                    )
                d["full_rbuf"] = ref.nav
                d["nominal_short"] = d.apply(
                    lambda r: r.qty * 300 * records[r.name, r.contract].open
                    if r.qty
                    else 0.0,
                    axis=1,
                )
                d["total_return_index_close"] = idx.reindex(d.index)
                d["residual_beta_notional"] = d.beta * d.stock - d.nominal_short
                metrics.append(
                    (
                        scope,
                        mode,
                        len(d),
                        d.index[-1],
                        d.nav.iloc[-1] - 1,
                        (d.nav / d.nav.cummax().clip(lower=1) - 1).min(),
                        d.margin_gap.max(),
                        d.forced_reduce.sum(),
                        (d.qty < d.target).sum(),
                        d.transfer.abs().sum(),
                        d.fees.sum(),
                        d.slip.sum(),
                        d.mirror_nav.iloc[-1] - 1,
                    )
                )
                all_d.append(d.reset_index().assign(scope=scope, mode=mode))
                all_o.append(o.assign(scope=scope, mode=mode))
    save("D4/accounts.parquet", pd.concat(all_d))
    save("D4/futures_orders.parquet", pd.concat(all_o))
    save("D4/warmup.csv", pd.concat(warm))
    save(
        "D4/moves.parquet",
        pd.DataFrame(
            moves,
            columns="scope mode date phase paid_cny earmarked_or_retained_cny rotations".split(),
        ),
    )
    save("D4/restart.csv", pd.DataFrame(restart, columns=["scope", "date", "events"]))
    save(
        "D4/summary.csv",
        pd.DataFrame(
            metrics,
            columns="scope mode n end net MDD max_margin_gap forced_reduce limited_days transfer_gross fees slip mirror_net".split(),
        ),
    )


if __name__ == "__main__":
    d4()

"""M1 fixed signal cohorts, corporate-action returns, matched entries and order-level rejections."""

from collections import Counter
from runtime50f import (
    OUT,
    CLOCKS,
    MODES,
    parent,
    np,
    pd,
    save,
    matrix,
    read_book,
    load_market,
)
from paths47 import PRIVATE


class StockReturns:
    def __init__(self, m):
        self.m = m
        op, cl = [
            pd.read_parquet(PRIVATE / (s + ".parquet"))
            .reindex(index=parent.DAYS, columns=m.symbols)
            .to_numpy()
            for s in ("open", "close")
        ]
        self.trading = (m.buy | m.sell) & np.isfinite(cl) & (cl > 0)
        self.end = parent.DAYS.get_loc("2026-10-12")
        rows, cols = op.shape
        idx = np.arange(cols)
        self.intra = np.full(op.shape, np.nan)
        self.night = self.intra.copy()
        self.reasons = np.full(op.shape, "missing_raw_quote", dtype="U25")
        qok = np.isfinite(op) & np.isfinite(cl) & (op > 0) & (cl > 0)
        self.intra[qok] = cl[qok] / op[qok] - 1
        ex_gross = np.ones(op.shape)
        ex_cash = np.zeros(op.shape)
        unknown = np.zeros(op.shape, dtype=bool)
        for i, it in m.actions.items():
            for j, _, div, _, ratio, _ in it:
                ex_gross[i, j] += ratio
                ex_cash[i, j] += div
        for i, j in m.unresolved | m.rights:
            unknown[i, j] = True
        explained = np.zeros(op.shape, dtype=bool)
        for i, j in m.covered | m.rights:
            explained[i, j] = True
        unknown |= m.factor_jump & ~explained
        known = np.zeros(cols, dtype=bool)
        known[list(m.sourced)] = True
        for i in range(self.end):
            nxt = idx.copy()
            ratio = np.ones(cols)
            if i + 1 in m.conversions:
                old, new, r = m.conversions[i + 1]
                nxt[old] = new
                ratio[old] = r
            ok = (
                np.isfinite(cl[i])
                & (cl[i] > 0)
                & np.isfinite(op[i + 1, nxt])
                & (op[i + 1, nxt] > 0)
            )
            terms = known & known[nxt] & ~unknown[i + 1, nxt]
            self.reasons[i, ok & ~terms] = "corporate_action_gap"
            good = ok & terms
            self.night[i, good] = (
                op[i + 1, nxt] * ratio * ex_gross[i + 1, nxt]
                + ex_cash[i + 1, nxt] * ratio
            )[good] / cl[i, good] - 1
            self.reasons[i, good & qok[i]] = "observed"
        self.intra[self.end :] = np.nan
        self.reasons[self.end :] = "beyond_terminal_open"
        self.total = (1 + self.intra) * (1 + self.night) - 1
        self.op = op
        self.cl = cl

    def identifiers(self, d, js):
        js = np.asarray(js, dtype=int).copy()
        for i, (old, new, _) in self.m.conversions.items():
            if d >= i:
                js[js == old] = new
        return js


def cohort(m, g, sr):
    stock_rows = []
    signal_rows = []
    members = []
    flags = []
    clocks = CLOCKS + ["D_nextopen"]
    for phase in (0, 1):
        ref = read_book(("raw_open", "drift", phase, "base"), "selections")
        ref = ref.loc[~ref.incumbent].copy()
        for clock in clocks:
            for mode in MODES:
                task = (clock, mode, phase, "base")
                sel = read_book(task, "selections")[["i", "p", "j"]].assign(
                    selected_in_book=True
                )
                flows = read_book(task, "flows")
                f = (
                    flows.loc[flows.shares.gt(0)]
                    .groupby(["i", "p", "j"])
                    .shares.sum()
                    .rename("bought_shares")
                    .reset_index()
                )
                f.i -= int(clock == "D_nextopen")
                x = (
                    ref[["i", "p", "j", "h"]]
                    .merge(sel, how="left", validate="1:1")
                    .merge(f, how="left", validate="1:1")
                )
                x["selected_in_book"] = x.selected_in_book.eq(True)
                x["bought_shares"] = x.bought_shares.fillna(0).astype(int)
                flags.append(x.assign(clock=clock, mode=mode, phase=phase))
        for (i, p), grp in ref.groupby(["i", "p"]):
            h = int(grp.h.iloc[0])
            leg = "ridge" if h == 10 else "h5"
            stocks = grp.j.to_numpy(int)
            bmk = np.array(list(g[i].r), dtype=int)
            assert set(stocks) <= set(bmk)
            signal = parent.DAYS[i - 1].strftime("%Y-%m-%d")
            for j in stocks:
                members.append(
                    (signal, i, p, j, m.symbols[j], phase, leg, 1 / len(stocks))
                )
            for offset in range(h + 1):
                d = i + offset
                ss = sr.identifiers(d, stocks)
                bb = sr.identifiers(d, bmk)
                if d >= sr.end:
                    intra = night = total = np.full(len(stocks), np.nan)
                    reason = np.repeat("beyond_terminal_open", len(stocks))
                    bi = bn = bt = np.nan
                    bnobs = 0
                    bmkgap = "beyond_terminal_open"
                else:
                    intra, night, total = (
                        sr.intra[d, ss],
                        sr.night[d, ss],
                        sr.total[d, ss],
                    )
                    reason = sr.reasons[d, ss]
                    bgood = np.isfinite(sr.total[d, bb])
                    bnobs = int(bgood.sum())
                    bi, bn, bt = [
                        np.mean(v[d, bb[bgood]]) if bnobs else np.nan
                        for v in (sr.intra, sr.night, sr.total)
                    ]
                    bmkgap = ",".join(
                        f"{k}={v}"
                        for k, v in sorted(Counter(sr.reasons[d, bb[~bgood]]).items())
                    )
                ok = np.isfinite(total)
                count = int(ok.sum())
                means = [
                    float(v[ok].mean()) if count else np.nan
                    for v in (intra, night, total)
                ]
                reasons = ",".join(
                    f"{k}={v}" for k, v in sorted(Counter(reason[~ok]).items())
                )
                signal_rows.append(
                    (
                        signal,
                        i,
                        p,
                        phase,
                        leg,
                        offset + 1,
                        len(stocks),
                        count,
                        count / len(stocks),
                        len(bmk),
                        bnobs,
                        bnobs / len(bmk),
                        *means,
                        bi,
                        bn,
                        bt,
                        reasons,
                        bmkgap,
                    )
                )
                for k, j in enumerate(stocks):
                    stock_rows.append(
                        (
                            i,
                            p,
                            phase,
                            j,
                            offset + 1,
                            d,
                            int(ss[k]),
                            intra[k],
                            night[k],
                            total[k],
                            reason[k],
                        )
                    )
    folder = OUT / "M1"
    x = pd.DataFrame(
        signal_rows,
        columns=(
            "signal_date i sleeve phase leg day original_n observed_n observed_weight benchmark_n benchmark_observed_n benchmark_observed_weight intraday overnight open_to_open benchmark_intraday benchmark_overnight benchmark_open_to_open missing benchmark_missing"
        ).split(),
    )
    for leg in ("intraday", "overnight", "open_to_open"):
        x["excess_" + leg] = x[leg] - x["benchmark_" + leg]
    save(x, folder / "cohort_signal_days.parquet")
    stock = pd.DataFrame(
        stock_rows,
        columns="entry_i sleeve phase j day evaluation_i effective_j intraday overnight open_to_open observation".split(),
    )
    returns = ("intraday", "overnight", "open_to_open")
    benchmark_columns = ["benchmark_" + col for col in returns]
    join_keys = ["entry_i", "sleeve", "phase", "day"]
    benchmarks = x.rename(columns={"i": "entry_i"})[join_keys + benchmark_columns]
    stock = stock.merge(benchmarks, on=join_keys, how="left", validate="many_to_one")
    for col in returns:
        stock["excess_" + col] = stock[col] - stock["benchmark_" + col]
    save(stock, folder / "cohort_security_days.parquet")
    save(
        pd.DataFrame(
            members,
            columns="signal_date entry_i sleeve j symbol phase leg initial_weight".split(),
        ),
        folder / "cohort_members.parquet",
    )
    save(pd.concat(flags, ignore_index=True), folder / "cohort_book_fills.parquet")
    benchmark_members = []
    for i in sorted(x.i.unique()):
        ids = np.array(list(g[i].r), dtype=int)
        benchmark_members.append(
            pd.DataFrame(
                {
                    "signal_date": parent.DAYS[i - 1].strftime("%Y-%m-%d"),
                    "entry_i": i,
                    "j": ids,
                    "symbol": m.symbols[ids],
                    "initial_weight": 1 / len(ids),
                }
            )
        )
    save(
        pd.concat(benchmark_members, ignore_index=True),
        folder / "cohort_benchmark_members.parquet",
    )
    rates = [
        "intraday",
        "overnight",
        "open_to_open",
        "benchmark_intraday",
        "benchmark_overnight",
        "benchmark_open_to_open",
        "excess_intraday",
        "excess_overnight",
        "excess_open_to_open",
    ]
    groups = x.groupby(["phase", "leg", "day"])
    summary = (
        groups[rates]
        .mean()
        .join(
            groups.agg(
                signal_days=("i", "size"),
                valid_signal_days=("open_to_open", "count"),
                original_stock_observations=("original_n", "sum"),
                common_stock_observations=("observed_n", "sum"),
                mean_initial_weight_covered=("observed_weight", "mean"),
                benchmark_observations=("benchmark_n", "sum"),
                common_benchmark_observations=("benchmark_observed_n", "sum"),
                mean_benchmark_initial_weight_covered=(
                    "benchmark_observed_weight",
                    "mean",
                ),
            )
        )
    )
    save(summary.reset_index(), folder / "cohort_decay.csv")
    save(
        stock.groupby(["phase", "day", "observation"])
        .size()
        .reset_index(name="stock_observations"),
        folder / "cohort_coverage.csv",
    )


def rejection(m, sr):
    parts = []
    for t in matrix():
        clock, mode, phase, tariff = t
        if tariff != "base" or clock.startswith("raw"):
            continue
        orders = read_book(t, "orders")
        buys = orders.loc[orders.clock.str.startswith("buy") & orders.plan.gt(0)].copy()
        if clock == "D_nextopen":
            buys.i += buys.clock.eq("buy_no_limit").astype(int)
        buys = buys.rename(columns={"clock": "order_clock"})
        i, j = buys.i.to_numpy(int), buys.j.to_numpy(int)
        buys["symbol"] = m.symbols[j]
        buys["date"] = parent.DAYS[i].strftime("%Y-%m-%d")
        buys["submitted"] = buys.submitted.fillna(0)
        delayed = clock == "D_nextopen"
        available = np.isfinite(m.up[i, j]) & np.isfinite(m.down[i, j])
        px = m.op[i, j] if delayed else m.cl[i, j]
        limits = np.rint(px * 100)
        active = sr.trading[i, j] if not delayed else (m.buy[i, j] | m.sell[i, j])
        no_limit = ~available | buys.order_clock.eq("buy_no_limit").to_numpy()
        over = limits > buys.limit_cents.to_numpy()
        lock = (~m.buy[i, j]) if delayed else (limits >= np.rint(m.up[i, j] * 100))
        reason = np.select(
            [no_limit, buys.submitted.eq(0), ~active, lock, over],
            [
                "no_legal_limit",
                "unsubmitted_lot_or_cash",
                "session_untradable",
                "upper_limit_lock",
                "price_above_order_limit",
            ],
            default="filled",
        )
        assert np.array_equal(reason == "filled", buys.external.gt(0)), (
            t,
            buys.loc[(reason == "filled") != buys.external.gt(0)].head(),
        )
        buys["reason"] = reason
        buys["intraday"] = sr.intra[i, j]
        buys["preceding_overnight"] = sr.night[i - 1, j]
        buys["following_overnight"] = sr.night[i, j]
        buys["planned_reference_CNY"] = buys.reference * buys.plan
        parts.append(buys.assign(clock=clock, mode=mode, phase=phase))
    x = pd.concat(parts, ignore_index=True)
    folder = OUT / "M1"
    save(x, folder / "buy_order_evidence.parquet")
    rows = []
    dist = []
    for key, g in x.groupby(["clock", "mode", "phase"]):
        submitted = g.submitted.gt(0)
        rejected = submitted & g.external.eq(0)
        counts = g.reason.value_counts()
        rows.append(
            [
                *key,
                len(g),
                g.plan.sum(),
                g.planned_reference_CNY.sum(),
                int(submitted.sum()),
                int(rejected.sum()),
                rejected.sum() / submitted.sum(),
                *[
                    int(counts.get(r, 0))
                    for r in (
                        "no_legal_limit",
                        "unsubmitted_lot_or_cash",
                        "session_untradable",
                        "upper_limit_lock",
                        "price_above_order_limit",
                        "filled",
                    )
                ],
            ]
        )
        for reason, sub in list(g.groupby("reason")) + [
            ("all_submitted_rejections", g.loc[rejected])
        ]:
            for column in ("intraday", "preceding_overnight", "following_overnight"):
                a = sub[column].dropna()
                dist.append(
                    [
                        *key,
                        reason,
                        column,
                        len(sub),
                        len(a),
                        a.mean(),
                        *a.quantile([0.1, 0.5, 0.9]).to_list(),
                    ]
                )
    save(
        pd.DataFrame(
            rows,
            columns="clock mode phase original_orders planned_shares planned_reference_CNY submitted rejected rejection_rate no_legal_limit unsubmitted_lot_or_cash session_untradable upper_limit_lock price_above_order_limit filled".split(),
        ),
        folder / "rejections.csv",
    )
    save(
        pd.DataFrame(
            dist,
            columns="clock mode phase reason component orders observed mean p10 median p90".split(),
        ),
        folder / "rejection_return_distributions.csv",
    )


if __name__ == "__main__":
    m = load_market()
    groups = parent.frames(m)
    sr = StockReturns(m)
    rejection(m, sr)
    cohort(m, groups, sr)

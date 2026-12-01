from base import *
from stepping import StepBook, compile_book
from crossing import clear
import tempfile


def timing(old, ids, k, h5_top, h5_pass):
    eligible = ids[ids >= 0]
    inside = set(eligible[: int(np.ceil(1.35 * k))])
    return (
        [s for s in eligible if s in old and s in inside]
        + [s for s in eligible if s in old and s not in inside and s in h5_top]
        + [s for s in eligible[:k] if s not in old and s in h5_pass]
    )[:k]


def run():
    assert timing(set(), np.arange(4), 2, set(), {0, 2}) == [0]
    m = book43.book(False)
    h = pd.read_parquet(RESULT / "scores_h5.parquet")
    r = book43.frozen(False)
    f = r.merge(
        h, on=["instrument", "entry_idx", "signal_date"], validate="1:1"
    ).dropna(subset=["score", "R"])
    rank = f.groupby("entry_idx")[["R", "score"]].rank()
    rank = rank.div(f.groupby("entry_idx").R.transform("size") + 1, axis=0)
    f["blend"] = rank.R * 0.7 + rank.score * 0.3
    corr = (
        rank.assign(date=f.signal_date)
        .groupby("date")
        .apply(lambda g: g.R.corr(g.score), include_groups=False)
    )
    save("M5/correlation.csv", corr.rename("rho").reset_index())
    hgrid = target_grid(m, f, "score", "Pool")[0]
    rgrid, k, w = book43.pack(m, f, f.R)
    bgrid = book43.pack(m, f, f.blend)
    passed = {
        e: set(m.symbols.get_indexer(g.instrument))
        for e, g in f.loc[rank.score >= 0.5].groupby("entry_idx")
    }
    ms = []
    daily = []
    holdings = []
    orders = []
    with tempfile.TemporaryDirectory() as tmp:
        libs = {
            x: compile_book(tmp, x != "H", x) for x in ["R", "H", "timing", "blend"]
        }
        for scope, st, en in windows(m)[:2]:
            a, b = m.days.get_indexer(pd.to_datetime([st, en]))
            td = rgrid.copy()
            rb = StepBook(libs["R"], m, rgrid, k, a, 10, True)
            hb = StepBook(libs["H"], m, hgrid, 10, a, 5)
            tb = StepBook(libs["timing"], m, td, k, a, 10, True, mode=0)
            bb = StepBook(libs["blend"], m, bgrid[0], k, a, 10, True)
            ref = book43.mode_run(m, (rgrid, k, w), (a, b, b), 1)
            mix = (
                pd.read_parquet(RESULT / "cross/daily.parquet")
                .query(
                    "core=='Rbuf' and satellite=='H5_T10' and feedback==1 and scope==@scope"
                )
                .set_index("date")
            )
            summaries = {"common_Rbuf": ref}
            for i in range(a, b + 1):
                p = (i - a) % 10
                inv = tb.snapshot()[2]
                old = set(inv[inv[:, 0] == p, 1].astype(int))
                chosen = timing(
                    old, rgrid[i], k[i], set(hgrid[i, :10]), passed.get(i, set())
                )
                tb.ranks[i, :] = -1
                tb.ranks[i, : len(chosen)] = chosen
                if i + 10 <= b:
                    holdings.append(
                        (
                            scope,
                            m.days[i],
                            len(old & set(chosen)),
                            len(chosen),
                            int(k[i]),
                            len(old),
                        )
                    )
                results = {}
                ev = {}
                for name, bk in [
                    ("timing", tb),
                    ("blend", bb),
                    ("ridge", rb),
                    ("h5", hb),
                ]:
                    v, e = bk.step(i, b)
                    results[name] = v
                    ev[name] = e
                adj, _ = clear([(0.7, ev["ridge"]), (0.3, ev["h5"])], m.n)
                weights = [0.7, 0.3]
                sums = {
                    s: 0.0 for s in ["nav", "cash", "fee", "buy", "sell", "crossed"]
                }
                assets = set()
                for (ex, credit), bk, name, wt in zip(
                    adj, [rb, hb], ["ridge", "h5"], weights
                ):
                    e = ev[name]
                    credit_by_phase = np.bincount(
                        e[:, 0].astype(int), weights=credit, minlength=bk.h
                    )
                    for phase in np.flatnonzero(credit_by_phase):
                        bk.lib.refund(int(phase), credit_by_phase[phase])
                    vals = results[name]
                    for col, x in [
                        ("nav", vals[0] + credit.sum()),
                        ("cash", vals[1] + credit.sum()),
                        ("fee", vals[2] - credit.sum()),
                        ("crossed", vals[3] + np.maximum(e[:, 3] - ex, 0).sum()),
                        ("buy", ex.clip(0).sum()),
                        ("sell", (-ex).clip(0).sum()),
                    ]:
                        sums[col] += wt * x
                    assets.update(bk.snapshot()[2][:, 1])
                    orders.extend(
                        (
                            scope,
                            m.days[i],
                            "common_M2",
                            name,
                            int(row[0]),
                            int(row[1]),
                            row[2] * wt,
                            left * wt,
                        )
                        for row, left in zip(e, ex)
                    )
                for name, bk in [("blend", bb), ("timing", tb)]:
                    vals = results[name]
                    inv = set(bk.snapshot()[2][:, 1])
                    data = dict(zip(bk.fields, vals))
                    daily.append(
                        dict(
                            stage=scope,
                            date=m.days[i],
                            arm=name,
                            overlap_M2=len(inv & assets),
                            **data,
                        )
                    )
                    orders.extend(
                        (
                            scope,
                            m.days[i],
                            name,
                            "single",
                            int(row[0]),
                            int(row[1]),
                            row[2],
                            row[3],
                        )
                        for row in ev[name]
                    )
                daily.append(
                    dict(
                        stage=scope,
                        date=m.days[i],
                        arm="common_M2",
                        positions=len(assets),
                        **sums,
                    )
                )
            ridge = pd.read_parquet(RESULT / f"books/Rbuf/project/{scope}.parquet")
            alpha = pd.read_parquet(RESULT / f"books/H5_T10/project/{scope}.parquet")
            summaries.update(
                original_Rbuf=ridge,
                original_M1=(
                    0.7 * ridge[["nav", "cash", "fee", "buy", "sell", "crossed"]]
                    + 0.3 * alpha[["nav", "cash", "fee", "buy", "sell", "crossed"]]
                ),
            )
            for label, d in summaries.items():
                daily.extend(
                    d.reset_index().assign(stage=scope, arm=label).to_dict("records")
                )
            daily.extend(
                mix.reset_index()[["date", "nav", "cash", "fee"]]
                .assign(stage=scope, arm="original_M2")
                .to_dict("records")
            )
    d = pd.DataFrame(daily)
    save("M5/accounts.parquet", d)
    save(
        "M5/orders.parquet",
        pd.DataFrame(
            orders, columns="stage date arm leg phase stock flow external".split()
        ),
    )
    save(
        "M5/timing_seats.csv",
        pd.DataFrame(holdings, columns="stage date renewed allocated K old".split()),
    )
    for (stage, arm), g in d.groupby(["stage", "arm"]):
        v = g.sort_values("date").set_index("date")
        ms.append(sample_months(m, v, v.index[-1]).assign(stage=stage, arm=arm))
    mo = pd.concat(ms)
    save("M5/months.csv", mo)
    p = mo.pivot(index=["stage", "month"], columns="arm", values="net")
    cs = []
    for a, b in [
        ("blend", "common_M2"),
        ("timing", "common_Rbuf"),
        ("common_Rbuf", "original_Rbuf"),
        ("common_M2", "original_M2"),
        ("original_M2", "original_M1"),
    ]:
        cs += contrasts(a + "-" + b, (p[a] - p[b]).rename("delta").reset_index())
    save("M5/contrasts.csv", pd.DataFrame(cs))


if __name__ == "__main__":
    run()

from base import *
from results import sample
import tempfile


def main():
    m = book43.book(False)
    ranks = pd.read_parquet(RESULT / "scores_h5.parquet")
    grid = target_grid(m, ranks, "score", "Pool")[0]
    top = target_grid(m, ranks, "score", "Top10")
    lib = common.native()
    months = []
    days = []
    compare = []
    overlap = []
    for scope, st, en in windows(m)[:2]:
        a, b = m.days.get_indexer(pd.to_datetime([st, en]))
        for fee in ["project", "paper", "plus5", "plus10", "zero"]:
            f = FEE.get(fee, (0.0015, 0.0025) if fee == "plus5" else (0.002, 0.003))
            for name, h, k, buf in [
                ("short10", 5, 10, 0.15),
                ("long10", 10, 10, 0.15),
                ("short30", 5, 30, 0.15),
                ("long30", 10, 30, 0.15),
                ("exact", 5, 10, 0),
                ("legacy", 5, 10, 0),
                ("C1", 5, 10, 0),
            ]:
                if name in ("exact", "legacy", "C1") and fee not in (
                    "project",
                    "paper",
                ):
                    continue
                if name == "legacy":
                    with tempfile.NamedTemporaryFile() as tmp:
                        d = common.replay(lib, m, top, st, en, f, order=tmp.name)
                        t = pd.read_csv(
                            tmp.name,
                            header=None,
                            names="day phase stock target flow external fee blocked".split(),
                        )
                elif name == "C1":
                    dest = RESULT / "books/C1" / fee
                    d = pd.read_parquet(dest / f"{scope}.parquet")
                    t = pd.read_parquet(dest / f"{scope}_orders.parquet")
                else:
                    d, t = staggered.replay(
                        m, grid, a, b, f, hold=h, sleeves=h, denom=k, buffer=buf
                    )
                    assert check(d, t, m, a, b) < 1e-8
                if name in ("short10", "long30", "short30") and fee in (
                    "project",
                    "paper",
                ):
                    old = {
                        "short10": "H5_T10",
                        "long30": "H5score_H10_T30",
                        "short30": "H5_T30",
                    }[name]
                    np.testing.assert_allclose(
                        d.nav,
                        pd.read_parquet(
                            RESULT / f"books/{old}/{fee}/{scope}.parquet"
                        ).nav,
                        atol=1e-10,
                        rtol=0,
                    )
                tag = dict(stage=scope, arm=name, tariff=fee)
                days.append(d.reset_index().assign(**tag))
                months.append(sample_months(m, d, m.days[b]).assign(**tag))
                if fee in ("project", "paper"):
                    save(f"B3_B4/orders/{scope}_{fee}_{name}.parquet", t)
                    for day, g in t[t.target > 0].groupby("day"):
                        overlap.append(
                            (
                                scope,
                                fee,
                                name,
                                day,
                                sorted(g.stock.unique()),
                                g.fee.sum(),
                            )
                        )
    dm = pd.concat(months)
    save("B3_B4/months.csv", dm)
    save("B3_B4/daily.parquet", pd.concat(days))
    sets = pd.DataFrame(
        overlap, columns=["stage", "tariff", "arm", "day", "targets", "target_row_fees"]
    )
    save("B3_B4/targets.parquet", sets)
    for fee, g in dm.groupby("tariff"):
        p = g.pivot(index=["stage", "month"], columns="arm", values="net")
        pairs = {
            "B3_T10": p.long10 - p.short10,
            "B3_T30": p.long30 - p.short30,
            "B3_interaction": p.long10 - p.short10 - p.long30 + p.short30,
        }
        if "C1" in p:
            pairs.update(
                B4_total=p.short10 - p.C1,
                B4_domain=p.legacy - p.C1,
                B4_kernel=p.exact - p.legacy,
                B4_buffer=p.short10 - p.exact,
            )
        for name, series in pairs.items():
            z = series.dropna().rename("delta").reset_index()
            for r in contrasts(name, z):
                compare.append(dict(**r, seed=4601, tariff=fee))
            if name.startswith("B4"):
                z = z.rename(columns={"stage": "segment"}).assign(bp=z.delta * 10000)
                for seg, sub in [("all", z), *z.groupby("segment")]:
                    ix = (
                        sub.groupby("segment").bp.nlargest(3).index.get_level_values(-1)
                    )
                    keep = ~sub.index.isin(ix)
                    _, lo, hi, _ = sample(sub)
                    compare.append(
                        dict(
                            comparison=name,
                            stage=seg,
                            n=len(sub),
                            bp=sub.bp.mean(),
                            lower=lo,
                            upper=hi,
                            drop3=sub.loc[keep, "bp"].mean(),
                            dropped=" ".join(sub.loc[~keep, "month"]),
                            seed=4501,
                            tariff=fee,
                        )
                    )
    c = pd.DataFrame(compare)
    src = (
        pd.read_csv(E45 / "followup_r2/results/contrasts.csv")
        .query("contrast=='B10 - C1'")
        .set_index(["fee", "segment"])
    )
    for r in c.query("comparison=='B4_total' and seed==4501").itertuples():
        np.testing.assert_allclose(
            [r.bp, r.lower, r.upper, r.drop3],
            src.loc[(r.tariff, r.stage), ["bp", "lo", "hi", "trimmed"]].to_numpy(float),
            atol=1e-8,
        )
    save("B3_B4/contrasts.csv", c)


if __name__ == "__main__":
    main()

from base import *
import gzip, json


def sectors(days, symbols):
    root = Path.home() / ".cache/a_share/ep32"
    old = pd.read_parquet(root / "extension_v2/sources/legacy_members.parquet").query(
        "level=='L2'"
    )
    cat = pd.read_parquet(root / "extension_v2/sources/legacy_catalog.parquet").query(
        "level=='L2'"
    )
    body = json.loads(
        gzip.decompress((OUT / "sources/index_classify/SW2014.json.gz").read_bytes())
    )["data"]
    l1 = pd.DataFrame(body["items"], columns=body["fields"])
    assert len(l1) == 28
    cross = cat.merge(
        l1[["industry_code", "industry_name"]],
        left_on="parent_code",
        right_on="industry_code",
        suffixes=("", "_L1"),
        validate="m:1",
    )
    assert len(cross) == len(cat)
    old = old.merge(cross[["index_code", "industry_name_L1"]], validate="m:1").rename(
        columns={"industry_name_L1": "sector", "con_code": "ts_code"}
    )
    modern = pd.read_parquet(root / "industry_v1/members.parquet").rename(
        columns={"l1_name": "sector"}
    )
    names = sorted(set(old.sector) | set(modern.sector))
    lookup = {s: i + 1 for i, s in enumerate(names)}
    d = np.zeros((len(days), len(symbols)), np.int16)
    for data, first, last in [(old, None, "2021-12-01"), (modern, "2022-01-01", None)]:
        lower = 0 if not first else days.searchsorted(first)
        upper = len(days) if not last else days.searchsorted(last)
        for r in (
            data[["ts_code", "in_date", "out_date", "sector"]]
            .drop_duplicates()
            .itertuples(index=False)
        ):
            code = r.ts_code[-2:] + r.ts_code[:6]
            if code not in symbols or pd.isna(r.in_date):
                continue
            a = max(lower, days.searchsorted(pd.Timestamp(r.in_date), side="right"))
            b = min(
                upper,
                days.searchsorted(pd.Timestamp(r.out_date))
                if pd.notna(r.out_date)
                else upper,
            )
            if a >= b:
                continue
            line = d[a:b, symbols.get_loc(code)]
            val = lookup[r.sector]
            line[:] = np.where((line == 0) | (line == val), val, -1)
    return d, ["未知"] + names


def fit():
    cols = book43.ci.COLS
    stocks = [c for c in cols if not c.startswith("market_")]
    m = book43.book(True)
    sector, names = sectors(m.days, m.symbols)
    tr = book43.weekly(True).copy()
    f = book43.frozen(True).query("signal_date>='2021-01-08'")
    pred = pd.read_parquet(
        E44 / "outputs/features/r78/800.parquet",
        columns=["signal_date", "entry_idx", "instrument", "h10", *cols],
    ).merge(f[["signal_date", "entry_idx", "instrument", "refit_R"]], validate="1:1")
    assert len(pred) == len(f)
    audits = []

    def transform(g, tag):
        g = g.copy()
        s = sector[
            m.days.get_indexer(g.signal_date), m.symbols.get_indexer(g.instrument)
        ]
        g["sector"] = s
        valid = g.sector > 0
        z = g.loc[valid, stocks]
        gb = z.groupby([g.signal_date[valid], g.sector[valid]])
        sd = gb.transform("std")
        z = (z - gb.transform("mean")) / sd.where(sd > 0)
        a = pd.DataFrame(
            dict(date=g.signal_date, unknown=~valid, rows=1, degenerate=0, missing=0)
        )
        a.loc[valid, "degenerate"] = sd.isna().sum(axis=1) + (sd == 0).sum(axis=1)
        a.loc[valid, "missing"] = z.isna().sum(axis=1)
        audits.append(a.groupby("date").sum().reset_index().assign(sample=tag))
        g.loc[:, stocks] = 0.0
        g.loc[valid, stocks] = z.fillna(0)
        return g

    ztr = transform(tr, "train")
    out = []
    for q, p in pred.groupby(pred.signal_date.dt.to_period("Q")):
        z = transform(p, "score")
        mask = tr.exit_idx < m.days.searchsorted(q.start_time)
        orig = book43.ci.ridge(tr[mask], cols, "target_rank")
        np.testing.assert_allclose(
            book43.ci.predict(p[cols], orig), p.refit_R, atol=1e-8, rtol=0
        )
        model = book43.ci.ridge(ztr[mask], cols, "target_rank")
        v = z[
            ["signal_date", "entry_idx", "instrument", "sector", "refit_R", "h10"]
        ].copy()
        v["sector_z"] = book43.ci.predict(z[cols], model)
        out.append(v)
    out = pd.concat(out)
    save("I3/scores.parquet", out)
    save("I3/coverage.csv", pd.concat(audits))
    hull = out[out.sector > 0].copy()
    g = hull.groupby(["signal_date", "sector"])
    r = g[["refit_R", "sector_z", "h10"]].rank()
    ic = []
    for (date, s), t in r.groupby([hull.signal_date, hull.sector]):
        if len(t) > 2:
            n = int(np.ceil(len(t) / 5))
            target = set(t.h10.nlargest(n).index)
            for arm in ["refit_R", "sector_z"]:
                ic.append(
                    (
                        date,
                        names[s],
                        arm,
                        len(t),
                        t[arm].corr(t.h10),
                        len(target & set(t[arm].nlargest(n).index)) / n,
                    )
                )
    save(
        "I3/within_sector.parquet",
        pd.DataFrame(ic, columns="date sector model n rank_ic head_hit".split()),
    )


if __name__ == "__main__":
    fit()

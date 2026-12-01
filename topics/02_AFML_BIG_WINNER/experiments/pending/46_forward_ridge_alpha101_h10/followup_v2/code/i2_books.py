from base import *
from industry_data import sectors
from industry import sampled
from scipy.sparse.csgraph import maximum_bipartite_matching
from scipy.sparse import csr_matrix
from engine import RANGES
from matching import covariates
from core42 import FIELDS
import sector46
import ctypes as ct, subprocess, tempfile


def native(tmp, m, sector):
    source = (
        (E42 / "state/weighted.cpp")
        .read_text()
        .replace(
            "const char *tracefile) {", "const char *tracefile, const int *calendar) {"
        )
    )
    source = source.replace(
        "int active=(i-start)%10;", "int active=calendar?0:(i-start)%10;"
    )
    source = sector46.instrument(source)
    # Freeze depends on previous close. First unfreeze restores staggered due dates.
    sd = pd.Series(m.days).shift()
    frozen = np.flatnonzero(sd.dt.to_period("M").eq("2021-12"))
    first, end = frozen[[0, -1]]
    source = source.replace(
        "bool decision=",
        f"if(i=={end + 1}) for(auto &h:lots[p]) if(h.second.due<=i) h.second.due=i+(p-active+10)%10; bool frozen=i>={first} && i<={end}; bool decision=!frozen && ",
    )
    source = source.replace("bool expired=", "bool expired=!frozen && ")
    src = Path(tmp) / "industry.cpp"
    src.write_text(source)
    so = src.with_suffix(".so")
    subprocess.run(
        ["g++", "-O3", "-std=c++17", "-shared", "-fPIC", str(src), "-o", str(so)],
        check=True,
    )
    fn = ct.CDLL(str(so)).replay
    fn.argtypes = (
        [ct.c_int] * 5
        + [ct.c_void_p] * 7
        + [ct.c_int] * 3
        + [ct.c_double] * 2
        + [
            ct.c_void_p,
            ct.c_char_p,
            ct.c_void_p,
            ct.c_char_p,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_int,
            ct.c_void_p,
        ]
    )
    return fn


def run(mode):
    m = book43.book(True)
    sector, names = sectors(m.days, m.symbols)
    heldout = [names.index(s) for s in ["银行", "非银金融", "医药生物"]]
    sector = np.ascontiguousarray(sector.clip(0), dtype="i4")
    codes = np.ascontiguousarray(np.roll(sector, 1, axis=0))
    cap, adv, _, _, source = covariates(m)
    # An official snapshot available after the close cannot be promoted to an as-of weight.
    f = book43.frozen(True).query("signal_date>='2021-01-08'").copy()
    if mode == "z":
        f = f.merge(
            pd.read_parquet(
                OUT / "I3/scores.parquet",
                columns=["entry_idx", "instrument", "sector_z"],
            ),
            validate="1:1",
        )
    if mode == "etf":
        from basket import basket

        bs, _, _, eligible, weights, known = basket()
        assert bs.m.symbols.equals(m.symbols)
    dims = (len(m.days), 800)
    coverage = []
    budgets = []
    capacity = []
    match_masks = []
    arms = ["A", "B", "C", "D", "D_native"] if mode != "z" else ["B_z"]
    plans = {
        k: (
            np.full(dims, -1, np.int32),
            np.zeros(dims),
            np.zeros(len(m.days), np.int32),
        )
        for k in arms
    }
    do_match = mode == "match"
    # Store only the seat-level draws before constructing each seed's weights.
    for e, g in f.groupby("entry_idx", sort=True):
        i = e - 1
        t = m.days[i]
        g = g.sort_values(["refit_R", "instrument"], ascending=False)
        pool = m.symbols.get_indexer(g.instrument)
        assert (pool >= 0).all() and m.members[i, pool].all()
        s = sector[i, pool]
        valid = s > 0
        if mode in ["heldout", "match", "z"]:
            valid &= ~np.isin(s, heldout)
        elif mode == "original3":
            valid &= np.isin(s, heldout)
        elif mode == "bank":
            valid &= s == heldout[0]
        elif mode == "etf":
            valid &= (
                eligible[i, pool]
                & weights[i - 1, pool]
                & weights[i - 6, pool]
                & known[i]
            )
        ids = pool[valid]
        ss = s[valid]
        caprow = cap[i, ids]
        k = len(ids) // 10
        sums = np.bincount(ss, weights=np.nan_to_num(caprow), minlength=len(names))
        total = sums.sum()
        ct0 = np.bincount(ss[:k], minlength=len(names))
        den = np.isfinite(caprow).sum()
        coverage.append(
            (
                t,
                e,
                len(pool),
                len(ids),
                den,
                total,
                len(set(ss)),
                sum(s == 0),
                m.days[int(source.iloc[i])] if pd.notna(source.iloc[i]) else None,
            )
        )
        if not len(ids):
            continue
        if do_match:
            rank = np.full((m.n, 2), np.nan)
            rank[pool] = pd.DataFrame({"cap": cap[i, pool], "adv": adv[i, pool]}).rank(
                pct=True
            )
        offsets = dict.fromkeys(arms, 0)
        zrank = (
            m.symbols.get_indexer(
                g.sort_values(["sector_z", "instrument"], ascending=False).instrument
            )
            if mode == "z"
            else None
        )
        for sec in np.unique(ss):
            group = ids[ss == sec]
            n = len(group)
            h = (n + 4) // 5
            budget = sums[sec] / total if total else 0.0
            w = ct0[sec] / k if k else 0.0
            budgets.append(
                (
                    e,
                    names[sec],
                    n,
                    np.isfinite(cap[i, group]).sum(),
                    budget,
                    w,
                    h,
                    ct0[sec],
                )
            )
            selected = {
                "A": (group, budget),
                "B": (group[:h], budget),
                "C": (group, w),
                "D": (group[:h], w),
                "D_native": (group[: ct0[sec]], w),
            }
            if mode == "z":
                selected = {"B_z": (zrank[np.isin(zrank, group)][:h], budget)}
            for arm, (p, weight) in selected.items():
                if weight <= 0 or not len(p):
                    continue
                ids_grid, w_grid, k_grid = plans[arm]
                start = offsets[arm]
                stop = start + len(p)
                ids_grid[e, start:stop] = p
                w_grid[e, start:stop] = weight / len(p)
                k_grid[e] += len(p)
                offsets[arm] = stop
            if do_match:
                for kind, (p, amt) in [
                    ("B", selected["B"]),
                    ("D", selected["D"]),
                    ("D_native", selected["D_native"]),
                ]:
                    if not amt or not len(p):
                        continue
                    other = np.setdiff1d(group, p)
                    mask = (abs(rank[p, None, :] - rank[other][None, :, :]) <= 0.1).all(
                        2
                    )
                    feasible = (
                        int(
                            (
                                maximum_bipartite_matching(
                                    csr_matrix(mask), perm_type="column"
                                )
                                >= 0
                            ).sum()
                        )
                        if mask.size
                        else 0
                    )
                    choices = sampled(int(t.strftime("%Y%m%d")), p, other, mask).astype(
                        "i2"
                    )
                    matches = (choices >= 0).sum(axis=1)
                    theoretical = min(len(p), n - len(p))
                    capacity.append(
                        (
                            e,
                            names[sec],
                            kind,
                            n,
                            len(p),
                            theoretical,
                            feasible,
                            matches.mean(),
                            amt,
                            amt * theoretical / len(p),
                            amt * feasible / len(p),
                            amt * matches.mean() / len(p),
                        )
                    )
                    match_masks.append((e, kind, p, choices, amt / len(p)))
    save(
        f"I2/{mode}_coverage.csv",
        pd.DataFrame(
            coverage,
            columns="signal entry full_pool U V total_cap sectors unknown cap_snapshot".split(),
        ),
    )
    save(
        f"I2/{mode}_budgets.parquet",
        pd.DataFrame(
            budgets,
            columns="entry sector n cap_known index_proxy ridge_budget target20 native".split(),
        ),
    )
    if do_match:
        save(
            "I2/matching_capacity.parquet",
            pd.DataFrame(
                capacity,
                columns="entry sector track n k upper feasible actual_mean budget upper_budget feasible_budget actual_budget".split(),
            ),
        )
    ms = []
    daily = []
    secrows = []
    endpoints = []
    with tempfile.TemporaryDirectory() as tmp:
        fn = native(tmp, m, sector)

        def replay(arm, packed, seed=0):
            ids, wt, k = packed
            for stage, span in enumerate(RANGES, 1):
                a, b, stop = m.days.get_indexer(pd.to_datetime(span))
                out = np.zeros((stop - a + 1, len(FIELDS)))
                vals = np.zeros((len(out), len(names), 4))
                cut = fn(
                    m.n,
                    a,
                    b,
                    stop,
                    ids.shape[1],
                    *[z.ctypes.data for z in (ids, k, *m.planes)],
                    len(m.planes[-1]),
                    -1,
                    1,
                    0.001,
                    0.002,
                    out.ctypes.data,
                    b"",
                    wt.ctypes.data,
                    b"",
                    None,
                    codes.ctypes.data,
                    len(names),
                    vals.ctypes.data,
                )
                assert cut > a
                d = pd.DataFrame(
                    out[: cut - a], index=m.days[a:cut].rename("date"), columns=FIELDS
                )
                tag = dict(stage=stage, arm=arm, seed=seed)
                secrows.append(sector46.summarize(d, vals[: len(d)], names, tag))
                ms.append(sample_months(m, d, m.days[b]).assign(**tag))
                if seed == 0:
                    daily.append(d.reset_index().assign(**tag))
                endpoints.append(
                    (
                        stage,
                        arm,
                        seed,
                        m.days[cut - 1],
                        d.nav.iloc[-1],
                        d.positions.mean(),
                        d.fee.sum(),
                    )
                )

        if not do_match:
            for arm, p in plans.items():
                replay(arm, p)
        else:
            for seed in range(100):
                for kind in ["B", "D", "D_native"]:
                    # With unmatched money left in cash, subset the weights on both sides identically.
                    rows = [r for r in match_masks if r[1] == kind]
                    width = max(1, plans[kind][2].max())
                    shape = (len(m.days), width)
                    left = np.full(shape, -1, np.int32)
                    peer = left.copy()
                    ww = np.zeros(shape)
                    kvec = np.zeros(len(m.days), np.int32)
                    for e, _, picks, choices, weight in rows:
                        ok = choices[seed] >= 0
                        n = ok.sum()
                        off = kvec[e]
                        end = off + n
                        left[e, off:end] = picks[ok]
                        peer[e, off:end] = choices[seed, ok]
                        ww[e, off:end] = weight
                        kvec[e] = end
                    replay(kind + "_original", (left, ww, kvec), 4601 + seed)
                    replay(kind + "_peer", (peer, ww, kvec), 4601 + seed)
    mo = pd.concat(ms)
    save(f"I2/{mode}_months.parquet", mo)
    if daily:
        save(f"I2/{mode}_daily.parquet", pd.concat(daily))
    save(f"I2/{mode}_sectors.parquet", pd.concat(secrows))
    save(
        f"I2/{mode}_endpoints.csv",
        pd.DataFrame(
            endpoints, columns="stage arm seed last nav positions fees".split()
        ),
    )
    if mode == "z":
        return
    if do_match:
        v = mo.pivot(index=["stage", "month", "seed"], columns="arm", values="net")
        pairs = {}
        for kind in ["B", "D", "D_native"]:
            val = (v[kind + "_original"] - v[kind + "_peer"]).groupby(
                ["stage", "month"]
            )
            pairs[kind + "_matched"] = val.mean().where(val.count() == 100)
    else:
        v = mo.pivot(index=["stage", "month"], columns="arm", values="net")
        pairs = dict(
            B_A=v.B - v.A,
            C_A=v.C - v.A,
            D_C=v.D - v.C,
            interaction=v.D - v.C - v.B + v.A,
            native_D=v.D_native - v.D,
        )
    stats = []
    for name, series in pairs.items():
        for omit in [False, True]:
            z = series.dropna().rename("delta").reset_index()
            if omit:
                z = z[z.month != "2021-12"]
            stats.extend(dict(**r, omit_transition=omit) for r in contrasts(name, z))
    save(f"I2/{mode}_contrasts.csv", pd.DataFrame(stats))


if __name__ == "__main__":
    run(sys.argv[1])

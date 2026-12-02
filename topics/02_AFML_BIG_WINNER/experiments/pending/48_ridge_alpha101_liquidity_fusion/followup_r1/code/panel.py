"""Build the previous-close union and document the evidence status of each benchmark weight."""

import json
from common48f import *
from base import E44
from industry_data import sectors
import features47
from models47 import data as model_data, ridge, predict, COLS

STYLES = ["size", "beta60", "mom20", "vol20", "illiq"]


def checked_pool():
    keys = ["signal_date", "instrument"]
    u = pd.read_parquet(SEALED / "F0/universe.parquet", columns=keys)
    tail = pd.Timestamp("2026-10-08")
    train, _ = model_data("300")
    q = tail.to_period("Q")
    fit = train[(train.h10_mature < q.start_time) & (train.signal_date < q.start_time)]
    model = ridge(fit, COLS, "target_rank")
    g = pd.read_parquet(
        E44 / "outputs/features/r78/300.parquet",
        columns=keys + COLS,
        filters=[("signal_date", "=", tail)],
    )
    g["A"] = predict(g[COLS], model)
    h = pd.read_parquet(
        E46 / "execution_r2/results/scores_h5.parquet",
        filters=[("signal_date", "=", tail)],
    )
    g = g.merge(h[keys + ["score"]], on=keys, validate="1:1").query(
        "A==A and score==score"
    )
    save(
        g[keys + ["A", "score"]].assign(
            train_rows=len(fit), latest_maturity=fit.h10_mature.max()
        ),
        "F0_data/valuation_only_pool.parquet",
    )
    return pd.concat([u.assign(frozen=True), g[keys].assign(frozen=False)])


def build():
    u = checked_pool()
    m = parent.Market("300")
    close = pd.read_parquet(PRIVATE / "close.parquet")
    adj = pd.read_parquet(PRIVATE / "qfq_close.parquet")
    rr = adj.pct_change(fill_method=None)
    price = pd.DataFrame(m.cl, index=DAYS, columns=m.symbols)
    ret = price.pct_change(fill_method=None)
    for i, ev in m.actions.items():
        sums = {}
        for j, r, div, pay, ratio, listing in ev:
            a, b = sums.get(j, (0.0, 0.0))
            sums[j] = a + div, b + ratio
        for j, (div, ratio) in sums.items():
            if i and np.isfinite(m.cl[i - 1, j] + m.cl[i, j]):
                ret.iat[i, j] = (m.cl[i, j] * (1 + ratio) + div) / m.cl[i - 1, j] - 1
    for i, j in (
        set(zip(*np.where(m.factor_jump))) - m.covered | m.unresolved | m.rights
    ):
        ret.iat[i, j] = np.nan
    for i, (old, new, ratio) in m.conversions.items():
        ret.iat[i, old] = m.cl[i, new] * ratio / m.cl[i - 1, old] - 1
    # Raw feature code also writes a denominator audit. Redirect that one output explicitly.
    features47.OUT = OUT / "F0_data"
    feat = features47.raw_features(PRIVATE, "followup")
    benchmark = full_index().pct_change(fill_method=None).reindex(DAYS)
    beta = ret.copy() * np.nan
    for s in m.symbols:
        z = pd.concat([ret[s].rename("r"), benchmark.rename("b")], axis=1).dropna()
        beta[s] = (
            (
                z.r.rolling(60, min_periods=40).cov(z.b)
                / z.b.rolling(60, min_periods=40).var()
            )
            .reindex(DAYS)
            .ffill()
        )
    sw, names = sectors(DAYS, m.symbols)
    sw[DAYS.to_period("M") == pd.Period("2021-12")] = sw[DAYS.get_loc("2021-11-30")]
    # Use share counts known by the previous close, preserving provenance and staleness.
    caps = []
    floats = []
    for f in sorted((PRIVATE / "style_caps_20261117").glob("[0-9]" * 8 + ".json")):
        body = json.loads(f.read_text())["data"]
        t = pd.DataFrame(body["items"], columns=body["fields"])
        t.index = t.ts_code.str[-2:] + t.ts_code.str[:6]
        t = t.reindex(m.symbols)
        dt = pd.Timestamp(f.stem)
        floats.append(
            t.float_share.where(
                t.float_share.gt(0) & t.float_share.le(t.total_share * 1.0001)
            ).rename(dt)
        )
        caps.append(
            t.free_share.where(
                t.free_share.gt(0)
                & t.free_share.le(t.float_share * 1.0001)
                & floats[-1].notna()
            ).rename(dt)
        )
    free = features47.lagged_cap(close, pd.DataFrame(caps))
    fallback = features47.lagged_cap(close, pd.DataFrame(floats))
    size = free.fillna(fallback)
    raw = {
        "size": size,
        "beta60": beta,
        "mom20": (1 + rr).rolling(20).apply(np.prod, raw=True) - 1,
        "vol20": rr.rolling(20).std(),
        "illiq": feat["amihud20_raw"],
    }
    hist = pd.read_parquet(PRIVATE / "weights/snapshots.parquet")
    hist["date"] = pd.to_datetime(hist.trade_date)
    hist["symbol"] = hist.con_code.str[-2:] + hist.con_code.str[:6]
    anchors = {
        dt: g.set_index("symbol").weight.reindex(m.symbols, fill_value=0).to_numpy()
        / 100
        for dt, g in hist.groupby("date")
    }
    mem = (
        pd.read_parquet(PRIVATE / "daily_members.parquet")
        .reindex(columns=m.symbols)
        .to_numpy(bool)
    )
    union_held = defaultdict(set)
    for a in ARMS:
        for s in [1, 2]:
            h = pd.read_parquet(
                OUT / "books" / a / str(CAP) / str(s) / "holdings.parquet",
                columns=["i", "j"],
            )
            for i, gg in h.groupby("i"):
                union_held[i].update(gg.j.unique())
    pools = {
        dt: m.symbols.get_indexer(g.instrument) for dt, g in u.groupby("signal_date")
    }
    last = max(pools)
    first = min(pools)
    weights = None
    last_anchor = None
    reason = "no_anchor"
    # The effective rebalance applies to the return from the preceding close.
    # Weekly membership snapshots alone can reveal a change several sessions late.
    rebalances = set()
    for year in range(DAYS[0].year, DAYS[-1].year + 1):
        for month in [6, 12]:
            month_start = pd.Timestamp(year, month, 1)
            friday = month_start + pd.Timedelta(
                days=(4 - month_start.weekday()) % 7 + 7
            )
            rebalances.add(DAYS.searchsorted(friday, side="right"))
    rows = []
    audit = []
    for i, dt in enumerate(DAYS):
        if dt > last:
            break
        if dt in anchors:
            w = anchors[dt]
            last_anchor = dt
            assert (w > 0).sum() == 300 and abs(w.sum() - 1) < 0.001
            weights = w / w.sum()
            reason = ""
        elif weights is not None:
            held = weights > 0
            vals = ret.iloc[i].to_numpy()
            if np.any(held != mem[i]) or np.any(mem[i] != mem[i - 1]):
                weights = None
                reason = "adjustment_weight_or_membership_mismatch"
            elif not np.isfinite(vals[held]).all():
                weights = None
                reason = "missing_drift_return"
            else:
                weights[held] *= 1 + vals[held]
                weights /= weights.sum()
        if i + 1 in rebalances:
            weights = None
            reason = "scheduled_rebalance_missing_effective_weights"
        if dt < first or dt not in pools:
            continue
        ids = pools[dt]
        pool = np.zeros(len(m.symbols), bool)
        pool[ids] = True
        inindex = (weights > 0) if weights is not None else mem[i]
        held = np.array(sorted(union_held[i]), dtype=int)
        used = np.unique(
            np.r_[ids, np.flatnonzero(inindex), held, np.flatnonzero(mem[i])]
        )
        g = pd.DataFrame(
            dict(
                signal_date=dt,
                execution_i=i + 1,
                j=used,
                instrument=m.symbols[used],
                in_pool=pool[used],
                frozen_signal=dt != last,
                held_any=np.isin(used, held),
                in_index=inindex[used],
                membership_proxy=mem[i, used],
                transition_month=dt.to_period("M") == pd.Period("2021-12"),
                sw_l1=[names[k] if k > 0 else "" for k in sw[i, used]],
                free_cap=free.iloc[i, used].to_numpy(),
                float_cap_fallback=free.iloc[i, used].isna().to_numpy()
                & fallback.iloc[i, used].notna().to_numpy(),
                beta=beta.iloc[i, used].to_numpy(),
                security_return=ret.iloc[i + 1, used].to_numpy(),
                w_bench=np.nan if weights is None else weights[used],
                anchor=last_anchor,
                primary_gap=reason,
                weight_vintage="historical_monthend_publication_time_unattested",
            )
        )
        caps_today = free.iloc[i].to_numpy()
        g["w_free"] = (
            np.where(inindex[used], caps_today[used] / caps_today[inindex].sum(), 0)
            if np.isfinite(caps_today[inindex]).all()
            else np.nan
        )
        for k, v in raw.items():
            x = v.iloc[i].to_numpy()
            sample = np.sort(x[ids][np.isfinite(x[ids])])
            xx = x[used]
            g[k + "_rank"] = (
                np.where(
                    np.isfinite(xx),
                    (
                        np.searchsorted(sample, xx, "left")
                        + np.searchsorted(sample, xx, "right")
                    )
                    / (2 * len(sample))
                    - 0.5,
                    np.nan,
                )
                if len(sample)
                else np.nan
            )
        rows.append(g)
        audit.append(
            (
                dt,
                reason,
                last_anchor,
                len(ids),
                sum(inindex),
                len(held),
                len(used),
                g.w_bench.sum(min_count=1),
                g.w_free.sum(min_count=1),
                np.count_nonzero(g.float_cap_fallback),
            )
        )
    save(pd.concat(rows), "F0_data/attribution_panel.parquet")
    save(
        pd.DataFrame(
            audit,
            columns="signal_date primary_gap anchor pool_n index_n held_n union_n primary_sum secondary_sum size_fallback_n".split(),
        ),
        "F0_data/panel_days.csv",
    )
    assert len(rows) == 1390


from collections import defaultdict

if __name__ == "__main__":
    build()

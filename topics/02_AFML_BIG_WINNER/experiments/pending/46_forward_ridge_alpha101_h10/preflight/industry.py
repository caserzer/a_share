"""Reconstruct the EP42 eligible basket and compare I1 caliper rank denominators."""

from pathlib import Path
import sys
import pandas as pd
import numpy as np
from scipy.optimize import linear_sum_assignment

p = Path(__file__).resolve().parents[2]
ev = next(p.glob("42_*/events")).resolve()
sys.path.insert(0, str(ev))
from event_account import Study, engine

s = Study()
m = s.m
res = ev / "results"
frozen = res / "etf"
ops = (
    pd.read_parquet(frozen / "opportunities.parquet")
    .query("group=='nativeindustry'")
    .set_index("entry_idx")
)
targ = (
    pd.read_parquet(frozen / "targets.parquet")
    .query("arm=='nativeindustry_ridge'")
    .groupby("entry_idx")
    .security_idx.agg(list)
    .to_dict()
)
raw = (
    pd.read_parquet(engine.LOCAL / "close.parquet")
    .reindex(index=m.days, columns=m.symbols)
    .to_numpy()
)
elig1 = np.zeros_like(raw, dtype=bool)
w = np.zeros_like(elig1)
known = np.ones(len(m.days), bool)
units = pd.read_csv(ev / "unit_history.csv", dtype={"code": str})
for code in ["512800", "512880", "512010"]:
    parts = [
        next(
            f
            for f in [
                res / f"{x}_{code}_{tag}.parquet"
                for x in ["complete", "compact", "basket"]
            ]
            if f.exists()
        )
        for tag in ["early", "later"]
    ]
    d = pd.concat([pd.read_parquet(f) for f in parts]).drop_duplicates()
    ii = m.days.get_indexer(pd.to_datetime(d.trade_date, format="%Y%m%d"))
    jj = m.symbols.get_indexer(d.con_code.str[-2:] + d.con_code.str[:6])

    def series(key, field, date):
        v = pd.read_parquet(res / f"{key}_{code}.parquet")
        v.index = pd.to_datetime(v[date])
        return v[~v.index.duplicated(keep="first")][field].reindex(m.days)

    shares = series("shares", "fd_share", "trade_date")
    nav = series("nav", "unit_nav", "nav_date")
    drift = (
        (shares.pct_change(fill_method=None).abs() > 0.2)
        & (nav.pct_change(fill_method=None).abs() > 0.2)
        & (shares.diff() * nav.diff() < 0)
    )
    coupons = {"512800": "2025-07-04", "512010": "2021-06-25"}
    if code in coupons:
        drift.loc[coupons[code]] = True
    seen = np.zeros(len(m.days), bool)
    seen[ii[ii >= 0]] = True
    k = (
        seen
        & np.isfinite(
            (shares.diff(5) * 1e4)
            .mask(drift.rolling(5, min_periods=1).max() > 0)
            .shift(1)
        )
        & (m.days >= units[units.code == code].start.min())
    )
    known &= k.to_numpy()
    valued = (
        (ii > 0)
        & (jj >= 0)
        & k.to_numpy()[ii]
        & (d.qty.to_numpy() > 0)
        & np.isfinite(raw[ii - 1, jj])
    )
    allowed = (
        valued
        & d.sub_flag.isin(["允许", "禁止"]).to_numpy()
        & np.isfinite(s.adv[ii, jj])
    )
    elig1[ii[allowed], jj[allowed]] = True
    refund = (
        valued
        & d.sub_flag.str.contains("允许|禁止|退补", na=False).to_numpy()
        & np.isfinite(nav.shift(1).to_numpy()[ii])
    )
    w[ii[refund], jj[refund]] = True
rows = []
bank = 0
bank_fraction = []
for e, g in ops.iterrows():
    i = e - 1
    sec = s.sector(i)
    pool = s.pool[e]
    mask = elig1[i] & w[i - 1] & w[i - 6] & np.isfinite(s.cap[e]) & (sec != "未知")
    elig = pool[mask[pool]] if known[i] else np.array([], int)
    assert len(elig) == g.covered, (e, len(elig), g.covered)
    top = np.array(targ.get(e, []), int)
    bank += (sec[top] == "银行").sum()
    if not len(top):
        continue
    bank_fraction.append((sec[top] == "银行").mean())
    assert np.isin(top, elig).all()
    cand = np.setdiff1d(elig, top)
    for source, den in [("800", pool), ("basket", elig)]:
        source_rr = {}
        for n, v in [("cap", s.cap[e]), ("adv", s.adv[i])]:
            a = np.full(m.n, np.nan)
            a[den] = pd.Series(v[den]).rank(pct=True)
            source_rr[n] = np.abs(a[top, None] - a[cand]) <= 0.10
        M = (sec[top, None] == sec[cand]) & source_rr["cap"] & source_rr["adv"]
        aa, bb = linear_sum_assignment(~M)
        # SplitMix64 is the EP41 deterministic, date-aware sampler, with security ID as salt.
        # Vectorize over the 100 registered seeds, preserving original target order.
        seed = np.arange(4601, 4701, dtype=np.uint64)[:, None]
        date = int(m.days[i].strftime("%Y%m%d"))
        free = np.ones((len(seed), len(cand)), bool)
        wins = 0
        for j, target in enumerate(top):
            mask = free & M[j]
            x = (
                np.uint64(date * 1000003 + int(target))
                + seed * np.uint64(1009)
                + cand.astype(np.uint64)
            )
            with np.errstate(over="ignore"):
                x = x + np.uint64(0x9E3779B97F4A7C15)
                x = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
                x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
                x = x ^ (x >> np.uint64(31))
            if not len(cand):
                continue
            hits = np.flatnonzero(mask.any(axis=1))
            picks = np.where(mask, x, np.iinfo(np.uint64).max).argmin(axis=1)
            free[hits, picks[hits]] = False
            wins += len(hits)
        rows.append(
            (source, len(top), M.any(axis=1).sum(), M[aa, bb].sum(), wins / 100)
        )
r = pd.DataFrame(rows, columns=["source", "seats", "any", "max", "mean_100_seeds"])
print("mean funded-day bank seat fraction", np.mean(bank_fraction))
print("bank", bank, "seats", ops["head"].sum())
g = r.groupby("source").sum()
print(g)
print(g.div(g.seats, axis=0))

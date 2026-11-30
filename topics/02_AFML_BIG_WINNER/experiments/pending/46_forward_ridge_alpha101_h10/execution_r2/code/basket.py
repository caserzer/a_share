"""Reconstruct the frozen ETF basket with the revision-2 preflight eligibility rules."""
from context46 import PENDING, np, pd
import sys


def basket():
    p = PENDING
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
    return s, ops, targ, elig1, w, known

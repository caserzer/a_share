from env45 import *
from rotation_accounts import check
from afml_big_winner.backtest import staggered
import gzip, json

PRIV = next(BASE.parent.glob("36_*/private"))
FUND = next(BASE.parent.glob("43_*/outputs/fundamental"))


def records(api):
    for f in sorted((FOLLOW / "sources/raw").glob(api + "-*")):
        rec = json.loads(gzip.decompress(f.read_bytes()))
        yield rec, pd.DataFrame(rec["data"]["items"], columns=rec["data"]["fields"])


def quality_events(symbols):
    fs = []
    for typ, field in [
        ("income_vip", "n_income_attr_p"),
        ("cashflow_vip", "n_cashflow_act"),
        ("balancesheet_vip", "total_hldr_eqy_exc_min_int"),
    ]:
        for f in sorted((FUND.parent / "sources").glob(typ + "_*.parquet")):
            fs.append(
                pd.read_parquet(
                    f,
                    columns=[
                        "ts_code",
                        "end_date",
                        "ann_date",
                        "f_ann_date",
                        "report_type",
                        field,
                    ],
                ).assign(owner=field)
            )
    fs.extend(
        d.assign(owner="total_assets") for r, d in records("balancesheet_vip") if len(d)
    )
    x = pd.concat(fs, ignore_index=True)
    x = x[x.ts_code.isin(symbols) & x.report_type.astype(str).eq("1")].copy()
    x["pub"] = pd.to_datetime(
        x[["ann_date", "f_ann_date"]].fillna("").max(axis=1), errors="coerce"
    )
    x["q"] = pd.to_datetime(x.end_date).dt.to_period("Q").astype("int64")
    fields = [
        "n_income_attr_p",
        "n_cashflow_act",
        "total_hldr_eqy_exc_min_int",
        "total_assets",
    ]
    out = []
    grouped = x.groupby(["ts_code", "pub", "q"])[fields]
    v = grouped.first().mask(grouped.nunique() > 1)
    for field in fields:
        published = (
            x[x.owner == field].set_index(["ts_code", "pub", "q"]).index.unique()
        )
        v["new_" + field] = v.index.isin(published)
    v = v.reset_index()
    for ticker, rows in v.groupby("ts_code", sort=False):
        history = {}
        last = -1
        for pub, changes in rows.groupby("pub", sort=True):
            for rec in changes.itertuples():
                k = rec.q
                last = max(last, k)
                a = history.setdefault(k, np.full(4, np.nan))
                arr = np.array([getattr(rec, c) for c in fields])
                obs = np.array([getattr(rec, "new_" + c) for c in fields])
                a[obs] = arr[obs]
            default = np.full(4, np.nan)
            now = history[last]
            prior = history.get(last - 4, default)
            endq = pd.Period(ordinal=last, freq="Q")
            trailing = (
                now[:2]
                if endq.quarter == 4
                else now[:2] + history.get(last - endq.quarter, default)[:2] - prior[:2]
            )
            eq = (now[2] + prior[2]) / 2
            assets = (now[3] + prior[3]) / 2
            out.append(
                (
                    ticker[-2:] + ticker[:6],
                    pub,
                    endq.end_time.normalize(),
                    trailing[0],
                    trailing[0] / eq if eq > 0 else np.nan,
                    trailing[1] / assets if assets > 0 else np.nan,
                )
            )
    return pd.DataFrame(
        out, columns=["instrument", "pub", "period", "earn", "roe", "cfo_assets"]
    )


def dividends(g):
    out = np.full(len(g), np.nan)
    audit = []
    groups = g.groupby("instrument").indices
    for rec, d in records("dividend"):
        ts = rec["params"]["ts_code"]
        sym = ts[-2:] + ts[:6]
        if sym not in groups or rec["code"] != 0 or len(d) >= 2000:
            continue
        real = d[d.div_proc.eq("实施")].drop_duplicates().copy()
        # Only cash events enter; an unidentified amount invalidates its affected window.
        real["ex"] = pd.to_datetime(real.ex_date, errors="coerce")
        real["pub"] = pd.to_datetime(real.imp_ann_date, errors="coerce")
        real["amount"] = real.cash_div_tax * real.base_share * 10000
        ids = groups[sym]
        t = pd.DatetimeIndex(g.signal_date.iloc[ids])
        v = np.zeros(len(ids))
        uncertain = np.zeros(len(ids), bool)
        for _, sub in real.groupby(["end_date", "ex_date"], dropna=False):
            row = sub.iloc[0]
            if pd.isna(row.ex):
                # Issued, potentially cash-paying plans with no implementation date.
                if sub.cash_div_tax.fillna(1).ne(0).any():
                    announced = pd.to_datetime(
                        sub.imp_ann_date.fillna(sub.ann_date), errors="coerce"
                    ).min()
                    if pd.notna(announced):
                        uncertain |= (t >= announced) & (
                            t < announced + pd.DateOffset(years=1)
                        )
                continue
            mask = (t >= row.ex) & (t < row.ex + pd.DateOffset(years=1))
            if row.cash_div_tax == 0:
                continue
            if (
                sub.amount.nunique(dropna=False) != 1
                or pd.isna(row.amount)
                or pd.isna(row.pub)
            ):
                uncertain |= mask
            else:
                known = t > row.pub
                v[mask & known] += row.amount
                uncertain |= mask & ~known
        v[uncertain] = np.nan
        out[ids] = v
        audit.append((sym, len(d), len(real), uncertain.sum()))
    pd.DataFrame(
        audit,
        columns=[
            "instrument",
            "response_rows",
            "implementation_rows",
            "unknown_stock_days",
        ],
    ).to_csv(RES / "dividend_coverage.csv", index=False)
    return out


def main():
    m = market(False)
    g = (
        pd.read_parquet(
            OUT / "scores.parquet",
            columns=["signal_date", "entry_idx", "instrument", "C1"],
        )
        .sort_values("signal_date")
        .reset_index(drop=True)
    )
    symbols = set(g.instrument.str[2:] + "." + g.instrument.str[:2])
    ev = quality_events(symbols)
    ev.to_parquet(RES / "fund_events.parquet")
    g = pd.merge_asof(
        g,
        ev.sort_values("pub"),
        by="instrument",
        left_on="signal_date",
        right_on="pub",
        allow_exact_matches=False,
    )
    caps = []
    industry = pd.read_parquet(PRIV / "industry.parquet")
    industry["symbol"] = industry.ts_code.str[-2:] + industry.ts_code.str[:6]
    g["industry"] = "未知"
    for sym, ids in g.groupby("instrument").indices.items():
        dates = g.signal_date.iloc[ids]
        ind = np.full(len(ids), "未知", object)
        for r in industry[industry.symbol.eq(sym)].itertuples():
            lo = pd.to_datetime(r.in_date)
            hi = (
                pd.to_datetime(r.out_date) if pd.notna(r.out_date) else pd.Timestamp.max
            )
            mask = (dates >= lo) & (dates < hi)
            ind[mask] = np.where(
                (ind[mask] == "未知") | (ind[mask] == r.l1_name), r.l1_name, "冲突"
            )
        g.loc[ids, "industry"] = ind
        path = FUND.parent / "sources" / f"cap_{sym}.parquet"
        if path.exists():
            d = pd.read_parquet(path)
            caps.append(
                pd.DataFrame(
                    dict(
                        instrument=sym,
                        signal_date=pd.to_datetime(d.trade_date),
                        cap=d.total_mv * 10000,
                    )
                )
            )
    g = g.merge(pd.concat(caps).drop_duplicates(), how="left", validate="m:1")
    g["div_yield"] = dividends(g) / g.cap.where(g.cap > 0)
    g["EP"] = g.earn / g.cap.where(g.cap > 0)
    ret = pd.read_parquet(PRIV / "qfq_close.parquet").pct_change(fill_method=None)
    idx = full_index().pct_change(fill_method=None)
    beta = ret.copy() * np.nan
    vol = beta.copy()
    for s in g.instrument.unique():
        obs = pd.concat([ret[s], idx], axis=1, join="inner").dropna()
        y, x = obs.iloc[:, 0], obs.iloc[:, 1]
        beta[s] = (y.rolling(60).cov(x) / x.rolling(60).var()).reindex(
            beta.index, method="ffill"
        )
        vol[s] = y.rolling(60).std().reindex(vol.index, method="ffill")
    i = ret.index.get_indexer(g.signal_date)
    j = ret.columns.get_indexer(g.instrument)
    assert min(i) >= 0 and min(j) >= 0
    g["beta"] = beta.to_numpy()[i, j]
    g["lowvol"] = -vol.to_numpy()[i, j]
    g["quality"] = np.where(g.industry.isin(["银行", "非银金融"]), g.roe, g.cfo_assets)
    g.loc[g.industry.isin(["未知", "冲突"]), "quality"] = np.nan

    def ranks(group):
        return group.rank() / (group.transform("count") + 1) - 0.5

    daily = g.groupby("signal_date")
    for k in ["C1", "EP", "lowvol", "div_yield"]:
        g[k + "_rank"] = ranks(daily[k])
    by = g.groupby(["signal_date", "industry"]).quality
    g["quality_rank"] = ranks(by).where(by.transform("count") >= 10)
    g["defensive"] = 0.5 * g.C1_rank + 0.5 * g[
        ["quality_rank", "lowvol_rank", "EP_rank", "div_yield_rank"]
    ].mean(axis=1, skipna=False)
    g["weak"] = gate_series(m)[g.entry_idx] == 0.5
    g["admit"] = g.beta.lt(0.7) & g.defensive.notna()
    # Certified dividend history is not available from historical vendor extraction alone.
    strict = pd.read_parquet(
        FUND / "strict/panel.parquet", columns=["signal_date", "instrument", "EP"]
    ).rename(columns={"EP": "certified_EP"})
    g = g.merge(strict, how="left", validate="1:1")
    g.to_parquet(RES / "defensive_inputs.parquet", index=False)
    audit = (
        g.assign(
            low_beta=g.beta.lt(0.7),
            quality_ok=g.quality_rank.notna(),
            div_ok=g.div_yield.notna(),
            ep_ok=g.EP.notna(),
            certified=g.certified_EP.notna(),
        )
        .groupby(["signal_date", "industry", "weak"])
        .agg(
            eligible=("instrument", "size"),
            low_beta=("low_beta", "sum"),
            dividend=("div_ok", "sum"),
            earning=("ep_ok", "sum"),
            quality=("quality_ok", "sum"),
            joint_low_beta=("admit", "sum"),
            certified_earning=("certified", "sum"),
        )
    )
    audit.to_csv(RES / "defensive_coverage.csv")
    for arm in ["defense", "defense_bridge", "defense_full", "defense_strict"]:
        use = g.copy()
        if arm != "defense_full":
            use = use[
                (~use.weak) | (use.admit if arm != "defense_strict" else False)
            ].copy()
        use["score"] = use.C1
        if arm == "defense":
            use.loc[use.weak, "score"] = use.loc[use.weak, "defensive"]
        ids = target_grid(m, use, "score", "Pool")[0]
        for fee in ("paper", "project", "zero"):
            dest = RES / "books" / arm / fee
            dest.mkdir(parents=True, exist_ok=True)
            for scope, first, end in windows(m):
                a, b = m.days.get_indexer(pd.to_datetime([first, end]))
                d, tr = staggered.replay(m, ids, a, b, FEE[fee])
                check(d, tr, m, a, b)
                d.to_parquet(dest / f"{scope}.parquet")
                tr.to_parquet(dest / f"{scope}_orders.parquet", index=False)


if __name__ == "__main__":
    main()

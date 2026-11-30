"""Build eligible R78 panels independently of labels and future score availability."""
import argparse
import hashlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PENDING = ROOT.parent
PRIVATE = next(PENDING.glob("36_*/private"))
WIDE = Path.home()/".cache/a_share/ep38_three_track/market"
EP42 = next(PENDING.glob("42_*"))
FEATURE_LIST = next(PENDING.glob("37_*/extensions/original78*/outputs/original_78_features.csv"))
OUT = ROOT/"outputs"
COLS = pd.read_csv(FEATURE_LIST).feature.tolist()
KEY = ["signal_date", "instrument"]
MARKET_END = pd.Timestamp("2026-10-12")
FIELDS = ["qfq_close","qfq_open","qfq_high","qfq_low","volume","money","turnover_rate"]


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def raw_fields(factor):
    if factor.startswith("market_"):
        return "CSI300 price index close"
    if factor.startswith("xsret_"):
        return "qfq_close | signal-date CSI300 membership"
    if factor.startswith("amp") or factor.startswith("pos"):
        return "qfq_high | qfq_low" + (" | qfq_close" if factor.startswith("pos") else "")
    for prefix, field in [("volume_rel","volume"),("money_rel","money"),("turnover_rel","turnover_rate")]:
        if factor.startswith(prefix):
            return field
    return "qfq_close"


def prepare(pool):
    sys.path.insert(0, str(next(PENDING.glob("40_*/lightgbm/followup/csi800_69"))))
    from inputs import membership, STORE
    sys.path.insert(0, str(PRIVATE.parent/"src"))
    from features import compute

    base = PRIVATE if pool == "300" else WIDE
    dest = OUT/"features/r78"
    dest.mkdir(parents=True, exist_ok=True)
    names = [base/f"{field}.parquet" for field in FIELDS]
    data = [pd.read_parquet(path).loc[:MARKET_END] for path in names]
    close, op = data[:2]
    days = close.index
    narrow = pd.read_parquet(PRIVATE/"daily_members.parquet").reindex(index=days, columns=close.columns, fill_value=False)
    members = narrow if pool == "300" else membership(days, close.columns)
    index = pd.read_parquet(PRIVATE/"market.parquet").close.reindex(days)
    returns = close.pct_change(fill_method=None)
    r300 = returns.where(narrow)
    xs_mean = r300.mean(axis=1)
    xs_std = r300.std(axis=1, ddof=0).where(r300.count(axis=1)>=100)
    eligible = members & close.gt(0).rolling(61).sum().eq(61) & (close.shift(5)/close.shift(60)).ne(1) & (close/close.shift(5)).ne(1)
    eligible.loc[days>=MARKET_END] = False
    sources = names + [PRIVATE/"daily_members.parquet", PRIVATE/"market.parquet", FEATURE_LIST, PRIVATE.parent/"src/features.py"]
    if pool == "800":
        sources += [STORE/"effective800.parquet", STORE/"effective_changes.csv"]
    records = []
    for lo in range(0, len(close.columns), 110):
        stocks = close.columns[lo:lo+110]
        i, j = np.where(eligible[stocks])
        if not len(i):
            continue
        block = compute(*[x[stocks] for x in data], narrow[stocks], index)
        # Cross-sectional normalization is computed over the entire contemporary
        # CSI300 even though feature construction is chunked by security.
        rel = returns[stocks].sub(xs_mean, axis=0).div(xs_std, axis=0)
        mask300 = narrow[stocks].to_numpy()
        for lag in range(20):
            vals = rel.shift(lag).to_numpy()[i,j].copy()
            vals[(i < lag) | (mask300[i,j] & ~mask300[np.maximum(0,i-lag),j])] = np.nan
            block[f"xsret_lag{lag}"] = vals
        f = pd.DataFrame({c: block[c] if c.startswith("xsret_lag") else block[c].to_numpy()[i,j] for c in COLS})
        good = np.isfinite(f).sum(axis=1).to_numpy() >= .8 * len(COLS)
        i, j = i[good], j[good]
        f = f.loc[good].copy()
        f["signal_date"] = days[i]
        f["instrument"] = stocks[j]
        f["entry_idx"] = i+1
        f["in300"] = mask300[i,j]
        for h in (5,10):
            e = i+h+1
            valid = e<len(days)
            label = np.full(len(i), np.nan)
            a = op[stocks].to_numpy()
            label[valid] = a[e[valid],j[valid]]/a[i[valid]+1,j[valid]]-1
            f[f"h{h}"] = np.where(np.isfinite(label),label,np.nan)
            f[f"m{h}"] = pd.Series(days).reindex(e).to_numpy()
        records.append(f)
    panel = pd.concat(records, ignore_index=True).sort_values(KEY).reset_index(drop=True)
    assert not panel.duplicated(KEY).any()
    panel.to_parquet(dest/f"{pool}.tmp", compression="zstd", index=False)
    (dest/f"{pool}.tmp").replace(dest/f"{pool}.parquet")
    pd.DataFrame({"path": list(map(str,sources)), "sha256":[digest(p) for p in sources]}).to_csv(dest/f"sources_{pool}.csv",index=False)
    stats = pd.concat([members.sum(axis=1).rename("members"),panel.groupby("signal_date").size().rename("eligible"),
                       panel.groupby("signal_date")[["h5","h10"]].count()],axis=1)
    stats.to_csv(dest/f"coverage_{pool}.csv",index_label="date")
    obs = panel.groupby("signal_date")[COLS].count().sum().rename("observed")
    dictionary = pd.read_csv(FEATURE_LIST).set_index("feature").join(obs)
    dictionary["eligible_rows"] = len(panel)
    dictionary["missing_fraction"] = 1-dictionary.observed/len(panel)
    dictionary["raw_fields"] = [raw_fields(c) for c in dictionary.index]
    dictionary["direction"] = "quarterly sign of mature training daily mean Spearman IC"
    dictionary.to_csv(dest/f"factor_coverage_{pool}.csv")
    if pool == "300":
        effective_ret = r300.where(r300.notna())
        r = index.pct_change(fill_method=None)
        state = pd.DataFrame({"index_ret20":index/index.shift(20)-1,
                              "index_vol20":r.rolling(20).std(ddof=0),
                              "breadth":(effective_ret>0).where(effective_ret.notna()).mean(axis=1),
                              "dispersion":effective_ret.std(axis=1,ddof=0),
                              "return_count":effective_ret.count(axis=1)},index=days)
        state.to_parquet(dest/"states.parquet")
    # Check historical population and values on the overlap with sealed EP42 files.
    if pool == "300":
        reference = pd.read_parquet(EP42/"state/results/scores.parquet", columns=KEY)
        weekly = pd.read_parquet(PRIVATE/"features.parquet",columns=KEY+["score_eligible"]+COLS).query("score_eligible")
        comparison = weekly.merge(panel,on=KEY,suffixes=("_old",""),validate="1:1")
        greatest = np.nanmax(abs(comparison[COLS].to_numpy()-comparison[[c+"_old" for c in COLS]].to_numpy()))
        assert greatest < 1e-10, greatest
    else:
        frames = sorted((EP42/"events/results/features").glob("*.parquet"))
        reference = pd.concat(pd.read_parquet(p,columns=KEY) for p in frames)
        old = pd.read_parquet(frames[len(frames)//2],columns=KEY+COLS)
        comparison = old.merge(panel,on=KEY,suffixes=("_old",""),validate="1:1")
        greatest = np.nanmax(abs(comparison[COLS].to_numpy()-comparison[[c+"_old" for c in COLS]].to_numpy()))
        assert greatest < 1e-10, greatest
    seen = panel.loc[panel.signal_date.isin(reference.signal_date.unique()), KEY]
    check = seen.merge(reference,on=KEY,how="outer",indicator=True,validate="1:1")._merge.value_counts()
    assert check.get("left_only",0)==0 and check.get("right_only",0)==0, check
    pd.DataFrame([dict(pool=pool,overlap_rows=len(reference),checked_value_rows=len(comparison),
                       max_value_error=greatest,eligible_rows=len(panel),first=panel.signal_date.min(),
                       last=panel.signal_date.max(),unlabeled_h5=panel.h5.isna().sum(),
                       unlabeled_h10=panel.h10.isna().sum())]).to_csv(dest/f"parity_{pool}.csv",index=False)
    print("R78 panel", pool, len(panel), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pool",choices=["300","800"])
    prepare(parser.parse_args().pool)

"""Materialize formula values on the signal day's historical index members."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from formula_engine import Engine

HERE = Path(__file__).resolve().parent
EP = HERE.parent
ROOT = EP.parent
OUT = EP / "outputs" / "features" / "alpha101"
OUT.mkdir(parents=True, exist_ok=True)
PRIVATE = next(ROOT.glob("36_*/private"))
MARKET800 = Path.home() / ".cache/a_share/ep38_three_track/market"
IND = Path.home() / ".cache/a_share/ep32"
PAPER = json.loads((HERE / "formulae.json").read_text())
AUTHOR = json.loads((HERE / "author_formulae.json").read_text())


def substitutions(fields):
    mapping={"open":"raw open","high":"raw high","low":"raw low","close":"raw close",
             "volume":"daily shares","returns":"qfq close-to-close, historical chain proxy",
             "cap":"EP43 historical total market cap in CNY","vwap":"daily money / daily shares, CNY per share",
             "indclass.sector":"SW L1 vintage interval proxy","indclass.industry":"SW L2 vintage interval proxy",
             "indclass.subindustry":"SW L3 vintage interval proxy"}
    return " | ".join(f"{x}={mapping[x] if x in mapping else 'mean daily CNY traded value over '+x[3:]+' sessions'}" for x in fields.split())



def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def categories(days, symbols):
    oldsrc = IND / "extension_v2/sources"
    old = pd.read_parquet(oldsrc / "legacy_members.parquet").rename(columns={"con_code":"ts_code", "index_code":"group"})
    catalog = pd.read_parquet(oldsrc / "legacy_catalog.parquet").set_index("index_code")
    l1 = old[old.level.eq("L2")].copy()
    l1["group"] = l1.group.map(catalog.parent_code)
    old = pd.concat([old, l1.assign(level="L1")]).assign(era="old")
    new = pd.read_parquet(IND / "industry_v1/members.parquet")
    parts = [old]
    for level in ["L1", "L2", "L3"]:
        f = new[["ts_code", "in_date","out_date",level.lower()+"_code"]].copy()
        f = f.rename(columns={f.columns[-1]:"group"})
        parts.append(f.assign(era="new", level=level))
    allrows = pd.concat(parts,ignore_index=True).dropna(subset=["group"])
    allrows["instrument"] = allrows.ts_code.str[-2:] + allrows.ts_code.str[:6]
    allrows = allrows[allrows.instrument.isin(symbols)].copy()
    allrows["start"] = pd.to_datetime(allrows.in_date, format="%Y%m%d")
    allrows["end"] = pd.to_datetime(allrows.out_date, format="%Y%m%d")
    # Follow EP32's conservative transition-month and exact-boundary exclusions.
    old_end = days.searchsorted(pd.Timestamp("2021-12-01"))
    new_start = days.searchsorted(pd.Timestamp("2022-01-01"))
    groups = {}
    for level, label in [("L1","sector"), ("L2","industry"), ("L3","subindustry")]:
        mat = np.full((len(days), len(symbols)), -1, dtype=np.int32)
        subset = allrows[allrows.level.eq(level)].copy()
        subset["code"] = pd.factorize(subset.era + "_" + subset.group)[0]
        for row in subset.itertuples():
            j = symbols.get_loc(row.instrument)
            start = days.searchsorted(row.start, side="right")
            end = len(days) if pd.isna(row.end) else days.searchsorted(row.end)
            if row.era == "old":
                end = min(end, old_end)
            else:
                start = max(start,new_start)
            if end <= start:
                continue
            block = mat[start:end,j]
            mat[start:end,j] = np.where((block==-1) | (block==row.code), row.code, -2)
        groups["indclass."+label] = pd.DataFrame(mat,index=days,columns=symbols)
    return groups


def cap_panel(days, symbols):
    capdir = next(ROOT.glob("43_*/outputs/sources"))
    columns = {}
    for name in symbols:
        file = capdir / f"cap_{name}.parquet"
        if file.is_file():
            f = pd.read_parquet(file).drop_duplicates("trade_date")
            f.index = pd.to_datetime(f.trade_date, format="%Y%m%d")
            columns[name] = f.total_mv * 10000
    return pd.DataFrame(columns).reindex(index=days, columns=symbols)


def raw_high_low(days, symbols):
    release = json.loads(next(ROOT.glob("30_*/outputs/pit_v5/release.json")).read_text())
    source = Path(release["path"])
    manifest = pd.read_csv(next(ROOT.glob("38_*/three_track/results/wide_price_inputs.csv")))
    mats = {k: {} for k in ["high","low"]}
    for row in manifest[manifest.instrument.isin(symbols) & manifest.sha256.notna()].itertuples():
        path = source / row.price_file
        assert sha(path) == row.sha256, path
        fields = set(pq.ParquetFile(path).schema.names)
        use = [k for k in ["date","high","low","high_conflict","low_conflict"] if k in fields]
        df = pd.read_parquet(path,columns=use).set_index("date")
        for k in mats:
            if k in df:
                x = df[k].where(df[k]>0)
                if k+"_conflict" in df:
                    x = x.mask(df[k+"_conflict"].fillna(False))
                mats[k][row.instrument] = x
    return {k:pd.DataFrame(v).reindex(index=days,columns=symbols) for k,v in mats.items()}


def build(pool):
    corepool = "300" if pool == "300" else "800"
    root = PRIVATE if pool=="300" else MARKET800
    def read(k):
        return pd.read_parquet(root/(k+".parquet")).loc[:"2026-10-09"]
    fields = {k:read(k) for k in ("open","close","volume","money")}
    days, names = fields["close"].index, fields["close"].columns
    fields["returns"] = read("qfq_close").pct_change(fill_method=None)
    fields["vwap"] = fields["money"] / fields["volume"].where(fields["volume"]>0)
    if pool == "300":
        fields.update({k:read(k) for k in ["high","low"]})
        member = read("daily_members")
    else:
        fields.update(raw_high_low(days, names))
        sys.path.insert(0,str(next(ROOT.glob("40_*/lightgbm/followup/csi800_69"))))
        from inputs import membership
        member = membership(days,names)
        if pool == "800ex300":
            m300 = pd.read_parquet(PRIVATE / "daily_members.parquet")
            member &= ~m300.reindex(index=days,columns=names,fill_value=False)
    for k in ["open","high","low","close","volume","money","vwap"]:
        fields[k] = fields[k].where(fields[k]>0)
    fields["cap"] = cap_panel(days,names)
    fields.update(categories(days,names))
    e = Engine(fields, member)
    keys = pd.read_parquet(EP/f"outputs/features/r78/{corepool}.parquet", columns=["signal_date","instrument"])
    ix = days.get_indexer(keys.signal_date)
    jx = names.get_indexer(keys.instrument)
    assert min(ix.min(), jx.min()) >= 0
    keep = member.to_numpy()[ix,jx]
    if pool != "800ex300":
        assert keep.all()
    ix, jx = ix[keep], jx[keep]
    keys = keys[keep].reset_index(drop=True)
    encoded = {}
    record = []
    for name, formula in PAPER.items():
        vals = e.eval(formula).to_numpy()[ix,jx]
        safe = np.isfinite(vals) & (np.abs(vals) <= np.finfo("float32").max)
        data = np.where(safe, vals, np.nan).astype("f4")
        encoded[name] = data
        finite = keys.signal_date[safe]
        deps = sorted(set(re.findall(r"\b(?:open|high|low|close|returns|volume|adv\d+|vwap|cap|indclass\.\w+)\b",formula.lower())))
        norm = lambda s: re.sub(r"\s+", "", s.lower())
        record.append(dict(pool=pool, factor=name, formula=formula, fields=" ".join(deps),
                           eligibility_rows=len(data),finite_rows=int(safe.sum()),coverage=safe.mean(),
                           first=finite.min(),last=finite.max(), unique_values=np.unique(data[safe]).size,
                           direction="training_fold_signed_mean_rankIC", substitutions=substitutions(" ".join(deps)),
                           author_library="absent" if name not in AUTHOR else "identical_text" if norm(AUTHOR[name])==norm(formula) else "different_expression_text",
                           status="COMPUTED" if safe.any() else "NO_FINITE_COMPLETE_WINDOWS"))
        if int(name[-3:]) % 10 == 0:
            print(pool,name,flush=True)
    full = pd.concat([keys,pd.DataFrame(encoded)],axis=1)
    tmp = OUT/f"{pool}.partial"
    full.to_parquet(tmp,index=False,compression="zstd",row_group_size=64000)
    tmp.replace(OUT/f"{pool}.parquet")
    pd.DataFrame(record).to_csv(OUT/f"registry_{pool}.csv",index=False)
    print(pool,len(full),"complete",flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("pool",choices=["300","800","800ex300"])
    build(parser.parse_args().pool)

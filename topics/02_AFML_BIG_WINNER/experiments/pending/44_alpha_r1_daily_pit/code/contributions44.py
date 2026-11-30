"""Seal per-stock candidate contributions and reconstruct all six arms from saved inputs."""
import argparse
import json

import numpy as np
import pandas as pd

from signal_engine import ARMS, KEY, OUT, panel


def seal(family,h,pool):
    home = OUT/"signals"/family/f"h{h}"
    models = json.loads((home/"models.json").read_text())
    masks = pd.read_parquet(home/"masks.parquet").set_index("signal_date")
    f, cols = panel(family,pool,h,evaluation=True)
    scores = pd.read_parquet(home/f"{pool}.parquet")
    pd.testing.assert_frame_equal(f[KEY],scores[KEY])
    # CSI800 ex CSI300 is an exact row subset of R78 CSI800. Its factor values
    # and mask are identical and its scores are checked below on every row.
    shared = family=="r78" and pool=="800ex300"
    dest = home/"contributions"/("800" if shared else pool)
    dest.mkdir(parents=True,exist_ok=True)
    audits = []
    for q, g in f.groupby(f.signal_date.dt.to_period("Q")):
        ids = g.index
        mod = models[str(q)]
        candidates = [cols[j] for j in mod["candidate"]]
        file = dest/f"{q}.parquet"
        if not shared:
            active = {}
            for j in mod["candidate"]:
                c = cols[j]
                x = g[c].astype("float64").replace([np.inf,-np.inf],np.nan).fillna(mod["median"][j])
                active[c] = (x-mod["mean"][j])/mod["sd"][j]*mod["candidate_coef"][j]
            flat = pd.concat([g[KEY],pd.DataFrame(active)],axis=1)
            flat.to_parquet(file,index=False,compression="zstd")
        read = pd.read_parquet(file)
        if shared:
            read = g[KEY].merge(read,on=KEY,how="left",validate="1:1")
        np.testing.assert_array_equal(read[KEY].to_numpy(),g[KEY].to_numpy())
        assert np.isfinite(read[candidates]).all().all()
        matrix = read[candidates].to_numpy()
        keep = masks.reindex(g.signal_date.unique())
        date_ids = keep.index.get_indexer(g.signal_date)
        expected = {"fixed_all":matrix.sum(axis=1)+mod["candidate_intercept"]}
        for arm in ARMS[:4]:
            daily = np.array([[name in actives for name in candidates] for actives in keep[arm]])
            expected[arm] = (matrix * daily[date_ids]).sum(axis=1)+mod["candidate_intercept"]
        # The full-pool reference has its own regression. Its contributions use the full
        # coefficient vector in models.json and the same retained raw feature panel.
        full = np.full(len(g),mod["full_intercept"])
        for j,c in enumerate(cols):
            vals = g[c].astype("float64").replace([np.inf,-np.inf],np.nan).fillna(mod["median"][j]).to_numpy()
            full += (vals-mod["mean"][j])/mod["sd"][j]*mod["full"][j]
        expected["full"] = full
        audit = {"quarter":str(q),"rows":len(g),"factors":len(candidates),"contribution_dir":str(dest.relative_to(OUT))}
        for arm in ARMS:
            diff = np.abs(scores.loc[ids,arm]-expected[arm])
            np.testing.assert_allclose(scores.loc[ids,arm],expected[arm],rtol=1e-10,atol=1e-9)
            audit[arm+"_max_abs_error"] = diff.max()
        audits.append(audit)
    pd.DataFrame(audits).to_csv(home/f"contribution_reconciliation_{pool}.csv",index=False)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("family",choices=["r78","alpha101"])
    p.add_argument("h",type=int,choices=[5,10])
    p.add_argument("--pools",nargs="+",default=["300","800","800ex300"])
    a = p.parse_args()
    for pool in a.pools:
        seal(a.family,a.h,pool)
        print("contributions",a.family,a.h,pool,flush=True)

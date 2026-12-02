"""Rebuild seasonal geometry and score frozen coefficients with the sealed B5 factor sets."""

import warnings
import multiprocessing as mp
from types import SimpleNamespace
from common48f import *
from base import E44
from signal_engine import panel
from replay_books import layout

VARIANTS = ["staticQ", "long120", "ood_guard"]


def scores():
    frame, cols = panel("alpha101", "300", 5)
    folds = pd.read_parquet(E46 / "execution_r2/results/folds_h5.parquet").set_index(
        "quarter"
    )
    choices = pd.read_parquet(
        E46 / "followup_v2/results/B5/choices_h5.parquet"
    ).set_index(["date", "selector"])
    sealed = (
        pd.read_parquet(E46 / "execution_r2/results/scores_h5.parquet")
        .set_index(["signal_date", "instrument"])
        .score
    )
    u = pd.read_parquet(
        SEALED / "F0/universe.parquet",
        columns=["signal_date", "instrument", "entry_idx"],
    )
    wanted = set(u.signal_date)
    ic = pd.read_parquet(
        E44 / "outputs/signals/alpha101/h5/daily_training_factor_ic.parquet"
    )
    days = ic.index
    states = (
        pd.read_parquet(E44 / "outputs/features/r78/states.parquet")
        .iloc[:, :4]
        .reindex(days)
        .to_numpy()
    )
    good = ic.notna().any(axis=1).to_numpy()
    support = (days >= "2018-04-23") & np.isfinite(states).all(1)
    mat = frame.groupby("signal_date").m5.first().reindex(days)
    by = frame.groupby("signal_date").indices
    dist = np.full(len(days), np.nan)
    rows = []
    out = []
    last = None
    for q in days.to_period("Q").unique():
        pre = mat.lt(q.start_time).to_numpy() & good
        history = states[pre & support]
        if len(history) < 2:
            continue
        z = (states - history.mean(0)) / np.where(
            history.std(0) > 1e-12, history.std(0), 1
        )
        ref = dist[pre & np.isfinite(dist)]
        threshold = np.quantile(ref, 0.90) if len(ref) else np.nan
        for j in np.flatnonzero(days.to_period("Q") == q):
            t = days[j]
            domain = np.flatnonzero(mat.le(t).to_numpy() & good)[-60:]
            domain = domain[support[domain]]
            ds = np.linalg.norm(z[domain] - z[j], axis=1)
            near = domain[np.argsort(ds, kind="stable")[:30]]
            if len(near) == 30 and np.isfinite(z[j]).all():
                dist[j] = np.mean(np.linalg.norm(z[near] - z[j], axis=1))
            if t not in wanted:
                continue
            short = choices.loc[(t, "short")]
            assert (
                set(pd.to_datetime(short.neighbors)) == set(days[near])
                if np.isfinite(dist[j])
                else len(short.neighbors) == 0
            )
            fold = folds.loc[str(q)]
            sub = frame.iloc[by[t]]
            x = sub[fold.candidates].to_numpy(float)
            x = np.clip(x, *np.nanquantile(x, [0.01, 0.99], axis=0))
            sd = np.nanstd(x, axis=0, ddof=1)
            x = (
                np.nan_to_num(
                    (x - np.nanmean(x, axis=0)) / np.where(sd > 0, sd, np.nan)
                ).astype("f4")
                - fold.center
            )
            pred = {}
            for sel in ["short", "long", "static"]:
                ix = np.flatnonzero(
                    np.isin(fold.candidates, choices.at[(t, sel), "factors"])
                )
                pred[sel] = x[:, ix] @ fold.coefficients[ix] + fold.target_mean
            np.testing.assert_allclose(
                pred["short"], sealed.loc[t].reindex(sub.instrument), atol=1e-10, rtol=0
            )
            guarded, ood = ood_guarded_score(
                pred["short"],
                pred["static"],
                mean_neighbor_distance=dist[j],
                prequarter_q90_distance=threshold,
            )
            factors = set(short.factors)
            rows.append(
                (
                    t,
                    *z[j],
                    dist[j],
                    np.max(np.linalg.norm(z[near] - z[j], axis=1))
                    if len(near)
                    else np.nan,
                    len(ref),
                    threshold,
                    (ref <= dist[j]).mean()
                    if len(ref) and np.isfinite(dist[j])
                    else np.nan,
                    "UNKNOWN" if ood is None else "OOD" if ood else "NORMAL",
                    "nonfinite_distance_or_threshold" if ood is None else "",
                    factor_jaccard_turnover(last, factors)
                    if last is not None
                    else np.nan,
                    count_disjoint_windows(DAYS.get_indexer(days[near])),
                )
            )
            last = factors
            out.append(
                sub[["signal_date", "instrument", "entry_idx"]].assign(
                    staticQ=pred["static"], long120=pred["long"], ood_guard=guarded
                )
            )
    data = u.merge(pd.concat(out), validate="1:1")
    assert len(data) == len(u) == 407372 and len(rows) == 1389
    save(data, "R1_3/scores.parquet")
    save(
        pd.DataFrame(
            rows,
            columns="signal_date z1 z2 z3 z4 mean_distance max_distance reference_days pre_q90 percentile state reason factor_churn disjoint".split(),
        ),
        "R1_3/geometry.parquet",
    )


def job(pair):
    variant, seg = pair
    groups = {}
    for i, g in data.groupby("entry_idx"):
        d = vars(original[i]).copy()
        order = g.sort_values([variant, "instrument"], ascending=False)
        ids = market.symbols.get_indexer(order.instrument)
        d.update(alpha=list(ids), q={j: k + 1 for k, j in enumerate(ids)})
        groups[i] = SimpleNamespace(**d)
    parent.RESULT = OUT
    parent.replay(market, groups, "M2_liq_" + variant, CAP, seg)


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    scores()
    data = pd.read_parquet(OUT / "R1_3/scores.parquet")
    market = parent.Market("300")
    original = parent.frames(market)
    with mp.get_context("fork").Pool(6) as pool:
        pool.map(job, [(v, s) for v in VARIANTS for s in [1, 2]])

"""Replay frozen baseline engines into an isolated EP48 directory and compare records."""

from pathlib import Path
import sys
import multiprocessing as mp
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
E46 = next(ROOT.parent.glob("46_*"))
E47 = next(ROOT.parent.glob("47_*"))
OUT = ROOT / "execution_r2/results/F0"
KEY = ["signal_date", "instrument", "entry_idx"]


def joint():
    ridge = pd.read_parquet(
        E47 / "execution_r2/results/scores_300.parquet", columns=KEY + ["A"]
    )
    sat = pd.read_parquet(E46 / "execution_r2/results/scores_h5.parquet")
    frame = ridge.merge(sat, on=KEY, validate="1:1")
    frame = frame[np.isfinite(frame.A) & np.isfinite(frame.score)].copy()
    liq = pd.read_parquet(
        E47 / "execution_r2/results/f0_300_daily.parquet",
        columns=KEY[:2] + ["amihud20_raw", "adv20_raw"],
    )
    frame = frame.merge(liq, on=KEY[:2], how="left", validate="1:1")
    for col, rank in [("A", "r"), ("score", "q")]:
        frame = frame.sort_values(
            ["entry_idx", col, "instrument"], ascending=[True, False, False]
        )
        frame[rank] = frame.groupby("entry_idx").cumcount() + 1
    frame["N"] = frame.groupby("entry_idx").r.transform("size")
    for col, tag in [("amihud20_raw", "ami"), ("adv20_raw", "adv")]:
        x = frame[col].where(np.isfinite(frame[col]))
        if tag == "adv":
            x = 1 / x.where(x > 0)
        g = x.groupby(frame.entry_idx)
        n, rank = g.transform("count"), g.rank()
        frame["n_" + tag] = n
        frame["rank_" + tag] = rank
        frame[tag + "_ok"] = (n >= 30) & (3 * rank <= 2 * n)
    frame["stratum"] = np.select(
        [frame.n_ami < 30, frame.rank_ami.isna(), ~frame.ami_ok],
        ["thin", "missing", "high"],
        default="liquid",
    )
    frame.sort_values(["entry_idx", "r"]).to_parquet(
        OUT / "universe.parquet", index=False
    )
    coverage = (
        ridge.groupby("entry_idx")
        .size()
        .rename("ridge")
        .to_frame()
        .join(frame.groupby("entry_idx").size().rename("joint"), how="outer")
    )
    coverage.to_csv(OUT / "coverage.csv")


def unit():
    sys.path.insert(0, str(E46 / "followup_v2/code"))
    import m5_books

    def save(name, frame):
        if name == "M5/accounts.parquet":
            frame.loc[
                frame.arm.isin(["common_Rbuf", "blend", "common_M2"]),
                ["stage", "date", "arm", "nav", "cash"],
            ].to_parquet(OUT / "unit_replay.parquet", index=False)

    m5_books.save = save
    m5_books.run()
    cols = ["stage", "date", "arm"]
    replay = pd.read_parquet(OUT / "unit_replay.parquet")
    src = pd.read_parquet(E46 / "followup_v2/results/M5/accounts.parquet")
    src = src[src.arm.isin(replay.arm.unique())]
    joined = replay.merge(
        src[cols + ["nav", "cash"]],
        on=cols,
        how="outer",
        indicator=True,
        validate="1:1",
    )
    assert joined._merge.eq("both").all()
    for k in ["nav", "cash"]:
        joined[k + "_abs"] = (joined[k + "_x"] - joined[k + "_y"]).abs()
        assert joined[k + "_abs"].notna().all()
    summary = joined.groupby(["stage", "arm"]).agg(
        days=("date", "size"), nav_abs=("nav_abs", "max"), cash_abs=("cash_abs", "max")
    )
    summary.to_csv(OUT / "unit_parity.csv")
    assert (summary[["nav_abs", "cash_abs"]] <= 1e-8).all().all()


def check_a(pair):
    capital, seg = pair
    broker.replay(market, scores, "A", capital, seg, "300")
    ref = E47 / "execution_r2/results/books/300/A" / str(capital) / str(seg)
    got = broker.OUT / "books/300/A" / str(capital) / str(seg)
    rows = []
    for file in sorted(ref.glob("*.parquet")):
        left = pd.read_parquet(got / file.name)
        right = pd.read_parquet(file)
        pd.testing.assert_frame_equal(left, right, check_exact=True)
        rows.append((capital, seg, file.stem, len(left), True))
    assert (ref / "status.json").read_bytes() == (got / "status.json").read_bytes()
    return rows


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    mode = sys.argv[1]
    if mode == "joint":
        joint()
    elif mode == "unit":
        unit()
    elif mode == "cny":
        sys.path.insert(0, str(E47 / "execution_r2/code"))
        import broker47 as broker

        broker.tests()
        market = broker.Market("300")
        scores = pd.read_parquet(E47 / "execution_r2/results/scores_300.parquet")
        broker.OUT = OUT / "ep47_replay"
        with mp.get_context("fork").Pool(4) as pool:
            rows = pool.map(
                check_a,
                [(cap, seg) for cap in [2000000, 5000000, 20000000] for seg in [1, 2]],
            )
        pd.DataFrame(
            sum(rows, []),
            columns=["capital", "segment", "table", "rows", "exact_match"],
        ).to_csv(OUT / "cny_parity.csv", index=False)
    else:
        raise ValueError(mode)

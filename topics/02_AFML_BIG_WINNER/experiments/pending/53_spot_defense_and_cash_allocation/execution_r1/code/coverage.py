"""Enumerate window contrasts, overlapping dates, frozen input coverage and all forward streams."""

from shared53 import CFG, OUT, ROOT, benchmark, csv, rt
import pandas as pd
import json
from pathlib import Path
from funds52 import raw


def run():
    q = pd.read_csv(OUT / "benchmark_quarters.csv").rename(
        columns={"quarter": "window"}
    )
    w = pd.read_csv(OUT / "common_windows.csv")
    joint = w.merge(
        q[["window", "partial", "negative", "deep"]], on="window", validate="m:1"
    )
    csv("quarter_accounts", joint)
    result = []
    for (window, ph), g in joint.groupby(["window", "phase"]):
        g = g.set_index("arm")
        c = g.loc["C02"]
        for other in ["C00", "K088"]:
            v = g.loc[other]
            change = (v.mdd - c.mdd) * 100
            result.append(
                dict(
                    window=window,
                    phase=ph,
                    control=other,
                    partial=c.partial,
                    negative=c.negative,
                    deep=c.deep,
                    improvement_pp=change,
                    net_gap_pp=(c.net - v.net) * 100,
                    outcome="flat"
                    if abs(change) < 1e-10
                    else ("improved" if change > 0 else "worse"),
                )
            )
    z = pd.DataFrame(result)
    csv("quarter_c02_contrasts", z)
    csv(
        "negative_quarter_counts",
        z[(~z.partial) & z.negative]
        .groupby(["phase", "control", "outcome"])
        .size()
        .unstack(fill_value=0)
        .reindex(columns=["improved", "flat", "worse"], fill_value=0)
        .reset_index(),
    )
    overlapping = []
    for c in pd.read_csv(OUT / "cross_quarters.csv").itertuples():
        for quarter in [c.left, c.right]:
            g = w[(w.window == quarter) & (w.arm == "C00") & (w.phase == 0)].iloc[0]
            days = benchmark().loc[c.peak : c.trough].index
            common = days[
                (days > pd.Timestamp(g.start)) & (days <= pd.Timestamp(g.end))
            ]
            overlapping.append(
                dict(
                    left=c.left,
                    right=c.right,
                    partial=c.partial,
                    quarter=quarter,
                    first=common.min(),
                    last=common.max(),
                    shared_sessions=len(common),
                )
            )
    csv("cross_quarter_overlap", overlapping)
    cov = []
    days = rt.engine.parent.DAYS
    for label, pattern in [
        ("ridge", "47_*/execution_r2/results/scores_300.parquet"),
        ("h5", "46_*/execution_r2/results/scores_h5.parquet"),
        ("joint", "48_*/execution_r2/results/F0/universe.parquet"),
    ]:
        path = next(ROOT.parent.glob(pattern))
        s = pd.read_parquet(path, columns=["entry_idx", "signal_date"])
        cov.append(
            dict(
                source=label,
                last_signal=s.signal_date.max(),
                last_session=days[s.entry_idx.max()],
                sha256=rt.engine.digest(path),
            )
        )
    for code in ["511010.SH", "518880.SH"]:
        cov.append(
            dict(
                source=code,
                last_session=pd.Timestamp(raw(code, "fund_daily").trade_date.max()),
            )
        )
    cov.append(dict(source="stock_market_calendar", last_session=days[-1]))
    csv("input_coverage", cov)
    rows = []
    fw = CFG["forward"]
    for track in fw["tracks"]:
        for typ, arms in [
            ("candidate", fw["candidates"]),
            ("reference", fw["reference_accounts"]),
            ("band_monitor", fw["band_event_controls"]),
        ]:
            for n in arms:
                for ph in [0, 1]:
                    rows.append(
                        dict(
                            track=track,
                            role=typ,
                            arm=n,
                            phase=ph,
                            status="FORWARD_PENDING",
                            as_of=CFG["registered_on"],
                            opening_receipts=0,
                            settlement_receipts=0,
                            anchor="2021-01-11"
                            if track == "continuous"
                            else "first eligible session after 2026-12-04",
                            verified_prefix="2026-09-18"
                            if track == "continuous"
                            else None,
                            last_replay="2026-10-08" if track == "continuous" else None,
                            next_missing_rank="2026-10-09"
                            if track == "continuous"
                            else None,
                        )
                    )
    assert len(rows) == 64
    csv("forward_streams", rows)
    csv(
        "conditional_items",
        [
            dict(
                item=k,
                when=v["when"],
                status="CONDITIONAL_NOT_IN_PRIMARY",
                scope=json.dumps(v, ensure_ascii=False),
            )
            for k, v in CFG["conditional"].items()
            if isinstance(v, dict)
        ],
    )
    repo = next(
        p for p in ROOT.parents if (p / "topics" / "02_AFML_BIG_WINNER").is_dir()
    )
    inp = pd.read_csv(ROOT / CFG["sources"]["ep50_inputs"])
    for x in inp.itertuples():
        path = (repo if x.base == "repo" else Path.home()) / x.path
        assert path.stat().st_size == x.bytes and rt.engine.digest(path) == x.sha256, (
            path
        )
    print(len(inp), "frozen inputs verified")


if __name__ == "__main__":
    run()

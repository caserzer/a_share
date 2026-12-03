"""Attribute marked stock P&L between successive sleeve rotations to selected incumbent events."""

import multiprocessing as mp
import numpy as np
import pandas as pd
from books50 import directory, matrix, load_market
from environment50 import OUT


def events(task):
    cap, spec, clock, phase, seg, variant = task
    path = directory(task)
    sel = pd.read_parquet(path / "selections.parquet")
    custody = pd.read_parquet(path / "custody.parquet")
    acts = pd.read_parquet(path / "actions.parquet")
    daily = pd.read_parquet(path / "daily.parquet")
    end = daily.i.max()
    # Actual post-auction position through the next open. Attribute the overnight
    # ex-date share and cash entitlement to its security on the recognition date.
    t = custody.loc[custody.i < end].copy()
    q = (t.shares + t.pending).to_numpy()
    i, p, j = t.i.to_numpy(), t.p.to_numpy(), t.j.to_numpy()
    opening = market.op[i, j]
    next_px = market.op[i + 1, j].copy()
    for day, (old, new, ratio) in market.conversions.items():
        mask = (i + 1 == day) & (j == old)
        if mask.any():
            actions = (
                acts.query("i==@day and kind=='conversion_in' and j==@new")
                .set_index("p")
                .value
            )
            next_px[mask] = (
                market.op[day, new]
                * actions.reindex(p[mask], fill_value=0).to_numpy()
                / q[mask]
            )
    gain = q * (next_px - opening)
    assert np.isfinite(gain).all()
    idx = pd.MultiIndex.from_arrays([i + 1, p, j], names=["i", "p", "j"])
    for kind in ("entitlement", "share_entitlement"):
        series = acts.loc[acts.kind.eq(kind)].set_index(["i", "p", "j"]).value
        addon = (
            series.groupby(level=[0, 1, 2])
            .sum()
            .reindex(idx, fill_value=0)
            .to_numpy(dtype=float)
        )
        gain += addon * (np.nan_to_num(next_px) if kind == "share_entitlement" else 1.0)
    daily_value = {
        (int(a), int(b), int(c)): float(v) for a, b, c, v in zip(i, p, j, gain)
    }
    actual = {
        (int(row.i), int(row.p), int(row.j)): int(row.shares) for row in t.itertuples()
    }
    rows = []
    for r in sel[
        sel.buffer_only | sel.substitute | sel.substitute_lineage
    ].itertuples():
        start = r.i
        keys = [(d, r.p, r.j) for d in range(start, min(start + r.h, end))]
        days = sum(actual.get(k, 0) > 0 for k in keys)
        pnl = sum(daily_value.get(k, 0.0) for k in keys)
        rows.append(
            (
                cap,
                spec,
                phase,
                seg,
                start,
                r.p,
                "ridge" if r.h == 10 else "H5",
                r.j,
                r.rank,
                r.substitute,
                r.buffer_only,
                r.substitute_lineage,
                days,
                pnl,
            )
        )
    return rows


if __name__ == "__main__":
    market = load_market()
    tasks = [t for t in matrix() if t[2] == "raw_open" and t[4] and t[5] == "base"]
    with mp.get_context("fork").Pool(8) as pool:
        lists = pool.map(events, tasks)
    cols = "capital spec phase segment i sleeve leg j rank substitute buffer_only substitute_lineage held_days gross_position_pnl_cny".split()
    frame = pd.DataFrame([r for rs in lists for r in rs], columns=cols)
    frame.to_parquet(OUT / "retention_events.parquet", index=False)
    rows = []
    for cap, spec, _, phase, seg, _ in tasks:
        count = 3 if spec.startswith("C2") else 10
        for p in range(count):
            g = frame[
                (frame.capital == cap)
                & (frame.spec == spec)
                & (frame.phase == phase)
                & (frame.segment == seg)
                & (frame.sleeve == p)
            ]
            for label, mask in [
                ("substitute_selected", g.substitute),
                ("buffer_only", g.buffer_only),
                ("buffer_only_substitute", g.buffer_only & g.substitute_lineage),
            ]:
                z = g[mask]
                rows.append(
                    dict(
                        capital=cap,
                        spec=spec,
                        phase=phase,
                        segment=seg,
                        sleeve=p,
                        leg="ridge" if p < (2 if count == 3 else 5) else "H5",
                        category=label,
                        events=len(z),
                        held_days=z.held_days.sum(),
                        gross_position_pnl_cny=z.gross_position_pnl_cny.sum(),
                    )
                )
    pd.DataFrame(rows).to_csv(OUT / "retention_by_sleeve.csv", index=False)

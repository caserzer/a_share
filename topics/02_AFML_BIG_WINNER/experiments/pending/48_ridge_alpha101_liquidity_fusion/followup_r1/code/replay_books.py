"""Observe end-of-day custody in the sealed replay and run additional segregated books."""

import inspect
import multiprocessing as mp
import json
from common48f import *
from orders48 import directed


def observed_replay():
    source = inspect.getsource(parent.replay)
    key = "            if detail:\n"
    assert source.count(key) == 1
    source = source.replace(key, "            observe(i, pos, pending)\n" + key)
    scope = dict(
        vars(parent),
        RESULT=OUT,
        observe=observe,
        layout=layout,
        plan_open=plan,
        clear=clear,
    )
    exec(compile(source, "<sealed replay with custody observer>", "exec"), scope)
    return scope["replay"]


def layout(arm, cap):
    return parent.layout("H5_T10" if arm.startswith("H5_") else arm, cap)


def plan(arm, *args, **kwargs):
    global session
    session = args[1]
    if arm == "H5_liq_strict_top10_cash" and args[4] is not None:
        # Apply the strict absolute rank bound to renewals as well as new seats.
        from types import SimpleNamespace

        group = args[4]
        strict = {j: liquid and group.q[j] <= 10 for j, liquid in group.liq.items()}
        args = (*args[:4], SimpleNamespace(**{**vars(group), "liq": strict}), *args[5:])
    if arm.startswith("H5_liq"):
        arm = "M2_liq" + ("_strict_top10_cash" if "strict" in arm else "")
    return parent.plan_open(arm, *args, **kwargs)


def observe(i, pos, pending):
    p, j = np.where(pos + pending > 0)
    custody.append(
        pd.DataFrame(
            dict(
                i=i,
                phase=p,
                j=j,
                shares=pos[p, j].astype(int),
                pending=pending[p, j].astype(int),
            )
        )
    )


def clear(intents, pos, cash, px, buy, sell, star, date, symbols):
    joint = parent.clear(intents, pos, cash, px, buy, sell, star, date, symbols)
    if compare:
        split = []
        for sl in [slice(0, 10), slice(10, 15)]:
            split.append(
                parent.clear(
                    {j: v[sl] for j, v in intents.items()},
                    pos[sl],
                    cash[sl],
                    px,
                    buy,
                    sell,
                    star,
                    date,
                    symbols,
                )
            )
        for j, v in intents.items():
            sides = directed(v, buy[j], sell[j])
            r, h = sides[:10].sum(), sides[10:].sum()
            label = "opposing" if r * h < 0 else "same" if r * h > 0 else "single"
            sets = [
                (joint, slice(None)),
                (split[0], slice(0, 10)),
                (split[1], slice(10, 15)),
            ]
            for mode, ((after, fills, adjusted), sl) in zip(
                ["joint", "ridge", "h5"], sets
            ):
                if j not in fills:
                    continue
                flow, ext, fees, _ = fills[j]
                raw = sides[sl].sum()
                post = directed(adjusted[j], buy[j], sell[j]).sum()
                residual = post - ext.sum()
                mark = (
                    market.op[session, j] if session == last else market.cl[session, j]
                )
                crossings.append(
                    (
                        session,
                        j,
                        label,
                        mode,
                        r,
                        h,
                        min(abs(r), abs(h)) if r * h < 0 else 0,
                        ext.sum(),
                        *fees,
                        residual,
                        abs(residual) * px[j],
                        raw - post,
                        (raw - post) * px[j],
                        flow.sum() * (mark - px[j]),
                    )
                )
    return joint


def job(task):
    global custody, compare, crossings, last
    arm, cap, seg = task
    custody = []
    crossings = []
    compare = arm in ("M2", "M2_liq") and cap == CAP
    last = DAYS.get_loc(parent.SEG["300"][seg - 1][1])
    path = Path("books") / arm / str(cap) / str(seg)
    observed_replay()(market, groups, arm, cap, seg)
    status = json.loads((OUT / path / "status.json").read_text())
    assert status["status"] == "complete", status
    save(pd.concat(custody, ignore_index=True), path / "engine_custody.parquet")
    if compare:
        save(
            pd.DataFrame(
                crossings,
                columns="i j direction clearing ridge_intent h5_intent crossable external commission transfer stamp lot_shares lot_cny cash_feedback_shares cash_feedback_cny close_pnl".split(),
            ),
            path / "same_open.parquet",
        )


if __name__ == "__main__":
    market = parent.Market("300")
    groups = parent.frames(market)
    pairs = [
        (a, CAP)
        for a in [
            "M2",
            "M2_liq",
            "A",
            "H5_T10",
            "H5_liq_T10",
            "H5_liq_strict_top10_cash",
        ]
    ] + [("A", 14_000_000), ("H5_T10", 6_000_000), ("H5_liq_T10", 6_000_000)]
    if len(sys.argv) > 1:
        pairs = [pair for pair in pairs if pair[0] in sys.argv[1:]]
        assert pairs
    with mp.get_context("fork").Pool(8) as pool:
        pool.map(
            job, [(arm, cap, seg) for arm, cap in pairs for seg in [1, 2]], chunksize=1
        )

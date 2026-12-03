"""Execute atomic EP51 historical accounts. BLAS threads must be one per worker."""

import argparse
import multiprocessing as mp
import traceback
import os
from engine51 import *


def gridtask(a):
    return gridkey(a), dict(
        clock="C_2step_proxy",
        phase=a.phase,
        target=a.target_pct,
        policy=a.policy,
        width=a.base_width_pp,
    )


def diagnostics():
    for a in dict.fromkeys(a for _, a in band.diagnostic_arms()):
        for capped in (False, True):
            yield (
                diagkey(a, capped),
                dict(
                    clock=a.clock,
                    phase=a.phase,
                    target=30 if a.budget == "R350_H150" else 0,
                    policy="drift",
                    width=None,
                    rs=a.ridge_sleeves,
                    seats=a.ridge_seats,
                    reserve=1500000 if a.budget == "R350_cash150" else 0,
                    capped=capped,
                ),
            )


def controls():
    for ph in (0, 1):
        for policy, width in [("drift", None), ("fixed", 5), ("adaptive", 5)]:
            yield gridtask(band.GridArm(ph, 30, policy, width))
        a = band.DiagnosticArm("raw_open", 5, "15", ph, "R350_H150")
        yield next(t for t in diagnostics() if t[0] == diagkey(a, False))


def old_native():
    path = OUT / "F0/ep48_native"
    with override(parent, "RESULT", path):
        parent.replay(ctx[0], ctx[1], "A", CAP, 1)
    sealed = next(ROOT.parent.glob("48_*")) / "execution_r2/results/books/A/5000000/1"
    got = path / "books/A/5000000/1"
    # EP48's evaluator derives its seventh parquet from the native replay.
    alloc = pd.read_parquet(got / "allocations.parquet")
    orders = pd.read_parquet(got / "orders.parquet")
    market = ctx[0]
    for col, source in [("tradable_shares", "plan"), ("after_shares", "after_cash")]:
        v = alloc[source]
        alloc[col] = (
            np.maximum(0, v) * market.buy[alloc.i, alloc.j]
            + np.minimum(0, v) * market.sell[alloc.i, alloc.j]
        )
    stages = alloc.groupby(["i", "j"]).agg(
        plan_shares=("plan", "sum"),
        tradable_shares=("tradable_shares", "sum"),
        cash_shares=("after_shares", "sum"),
        allocated_ext=("external", "sum"),
        phase_fee=("fee", "sum"),
    )
    joined = orders.set_index(["i", "j"]).join(stages).fillna({c: 0 for c in stages})
    joined["actual_lot_residual_cny"] = (
        joined.cash_shares - joined.external
    ).abs() * joined.price
    joined.reset_index().to_parquet(
        got / "order_stages.parquet", index=False, compression="zstd"
    )
    assert {f.name for f in got.glob("*.parquet")} == {
        f.name for f in sealed.glob("*.parquet")
    }
    assert json.loads((got / "status.json").read_text()) == json.loads(
        (sealed / "status.json").read_text()
    )
    for file in got.glob("*.parquet"):
        pd.testing.assert_frame_equal(
            pd.read_parquet(sealed / file.name), pd.read_parquet(file), check_exact=True
        )
    jsonwrite(
        path / "parity.json",
        dict(
            days=1001,
            compared=sorted(f.name for f in got.glob("*.parquet")),
            exact=True,
        ),
    )


def job(task):
    key, kw = task
    try:
        if key == "native":
            old_native()
        else:
            run_book(ctx, key, **kw)
        return key, None
    except Exception:
        return key, traceback.format_exc()


def main():
    global ctx
    p = argparse.ArgumentParser()
    p.add_argument(
        "stage", choices=["controls", "diagnostics", "drifts", "binding", "frequency"]
    )
    p.add_argument("--workers", type=int, default=14)
    args = p.parse_args()
    ctx = context()
    if args.stage == "controls":
        ctx[-1].rename_axis("week_first").to_csv(OUT / "weekly_widths.csv")
        tasks = [("native", {})] + list(controls())
    elif args.stage == "diagnostics":
        tasks = list(diagnostics())
    elif args.stage == "frequency":
        from grid51 import frequency_tasks

        tasks = frequency_tasks()
    else:
        from grid51 import grid_tasks

        tasks = grid_tasks(args.stage)
    tasks = [t for t in tasks if not (OUT / t[0] / "receipt.json").is_file()]
    failures = []
    with mp.get_context("fork").Pool(args.workers, maxtasksperchild=8) as pool:
        for key, error in pool.imap_unordered(job, tasks, chunksize=1):
            print(key, error or "ok", flush=True)
            if error:
                failures.append(dict(key=key, error=error))
    jsonwrite(OUT / (args.stage + "_failures.json"), failures)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

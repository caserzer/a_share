"""Registered execution matrix. Each process owns its account output path."""

import argparse
import multiprocessing as mp
import json
import traceback
from inputs49 import verify, ROOT, OUT, parent
from history49 import replay


def matrix():
    for cap in (2_000_000, 5_000_000):
        primary = "C2_full" if cap == 2_000_000 else "C5_full"
        for seg in (1, 2):
            for arch in ("C2", "C5"):
                for mode in ("full", "sealed", "sub", "raw"):
                    yield arch + "_" + mode, cap, seg, 0, "base"
                for phase in range(1, 5 if arch == "C2" else 2):
                    yield arch + "_full", cap, seg, phase, "base"
                for variant in ("tariff", "cap15", "cap25"):
                    yield arch + "_full", cap, seg, 0, variant
            yield "B_conc_full", cap, seg, 0, "base"
            yield "M2_liq", cap, seg, 0, "tariff"
        for variant in ("drift", "band"):
            yield primary, cap, 0, 0, variant


def job(task):
    try:
        replay(market, groups, *task)
    except Exception:
        print(task, traceback.format_exc(), flush=True)
        return False
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    verify.verify(ROOT / "registration.sha256")
    verify.verify_baseline_replay(OUT)
    market = parent.Market("300")
    market.star_map = dict(enumerate(market.star))
    groups = parent.frames(market)
    tasks = list(matrix())
    if args.resume:

        def done(t):
            arm, cap, seg, phase, variant = t
            path = (
                OUT
                / "arms"
                / arm
                / str(cap)
                / variant
                / str(phase)
                / str(seg)
                / "status.json"
            )
            return (
                path.exists() and json.loads(path.read_text())["status"] == "complete"
            )

        tasks = [t for t in tasks if not done(t)]
    with mp.get_context("fork").Pool(args.workers, maxtasksperchild=3) as pool:
        ok = pool.map(job, tasks, chunksize=1)
    if not all(ok):
        raise RuntimeError("See individual task tracebacks")

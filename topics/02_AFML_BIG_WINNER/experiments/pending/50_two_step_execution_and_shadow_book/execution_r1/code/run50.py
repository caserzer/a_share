import argparse
import multiprocessing as mp
import traceback
from books50 import Book, directory, load_market, matrix, parent
from environment50 import verify, OUT


def job(task):
    try:
        Book(market, groups, task).run()
        print("complete", task, flush=True)
        return True
    except Exception:
        print("ERROR", task, traceback.format_exc(), flush=True)
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    verify.verify_baseline_replay(OUT)
    market = load_market()
    groups = parent.frames(market)
    tasks = [
        t
        for t in matrix()
        if not (args.resume and (directory(t) / "complete.json").exists())
    ]
    with mp.get_context("fork").Pool(args.workers, maxtasksperchild=3) as pool:
        result = pool.map(job, tasks, chunksize=1)
    if not all(result):
        raise RuntimeError("Incomplete accounts")

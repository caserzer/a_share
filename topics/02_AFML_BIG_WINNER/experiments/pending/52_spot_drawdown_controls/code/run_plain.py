import argparse
import multiprocessing as mp
from pathlib import Path

import runtime52 as rt

DEPS = (Path(__file__).resolve(), Path(rt.__file__).resolve())

def worker(task):
    name,phase = task
    if not rt.complete(name,phase,DEPS):
        rt.save_book(rt.plain_book(context,name,phase),name,phase,DEPS)
    return name,phase

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("stage",choices=["controls","fixed"])
    parser.add_argument("--workers",type=int,default=12)
    args=parser.parse_args()
    context=rt.engine.context()
    names=list(rt.CONFIG["arms"])[:6] if args.stage=="controls" else [f"K{x:03d}" for x in range(40,101)]
    tasks=[(n,p) for p in rt.CONFIG["phases"] for n in names]
    with mp.get_context("fork").Pool(args.workers,maxtasksperchild=6) as pool:
        for result in pool.imap_unordered(worker,tasks,chunksize=1):
            print(*result,flush=True)

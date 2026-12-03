import argparse
import multiprocessing as mp
from pathlib import Path

import controls52
import runtime52 as rt
import signals52

DEPS=tuple(Path(f).resolve() for f in (__file__,rt.__file__,signals52.__file__,controls52.__file__))


def run(task):
    name,phase=task
    if not rt.complete(name,phase,DEPS):
        book=controls52.ControlBook(context,inputs,name,phase)
        rt.save_book(book,name,phase,DEPS)
    return name,phase


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--workers",type=int,default=12)
    args=parser.parse_args()
    context=rt.engine.context()
    inputs=signals52.Inputs(context)
    tasks=[(n,p) for p in rt.CONFIG["phases"] for n in rt.CONFIG["arms"] if not n.startswith(("C","F"))]
    with mp.get_context("fork").Pool(args.workers,maxtasksperchild=4) as pool:
        for name,phase in pool.imap_unordered(run,tasks,chunksize=1):
            print(name,phase,flush=True)

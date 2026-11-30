"""Daily staggered equity book. Monetary outputs are fractions of initial capital."""

import ctypes
import subprocess
import tempfile
from pathlib import Path
from functools import lru_cache
import numpy as np
import pandas as pd

FIELDS = "nav cash fee crossed buy sell planned blocked_budget preopen gross_pnl hhi max_weight positions seat_budget selected empty_budget held_lots".split()
EVENTS = "day phase stock old_due due old_units units target flow external fee blocked".split()


@lru_cache(maxsize=1)
def kernel():
    source = Path(__file__).with_suffix(".cpp")
    # Compile to a private, process-local directory to avoid concurrent partial builds.
    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name) / "staggered.so"
    subprocess.run(
        ["g++", "-O3", "-std=c++17", "-shared", "-fPIC", str(source), "-o", str(path)],
        check=True,
    )
    lib = ctypes.CDLL(str(path))
    lib.tempdir = tmp
    return lib


def replay(
    m,
    ranks,
    start,
    end,
    fees,
    *,
    denom=10,
    hold=5,
    sleeves=5,
    schedule=None,
    gate=1.0,
    buffer=0.15,
    orders=True,
):
    """Replay inclusive market-row indices and return the strict daily path and event ledger.

    ranks uses -1 padding after the last eligible symbol. schedule identifies the
    due sleeve at each open (-1 skips that decision). denom is the allocated seat
    count, even if there are fewer eligible stocks. A missing held mark ends the
    path at the last estimable day.
    """
    import operator

    start, end, hold, sleeves = map(operator.index, (start, end, hold, sleeves))
    days = len(m.days)
    n = m.n
    if not (
        0 <= start <= end < days
        and sleeves > 0
        and hold > 0
        and 0 <= buffer <= 1
        and len(fees) == 2
        and np.isfinite(fees).all()
        and min(fees) >= 0
    ):
        raise ValueError("invalid account specification")

    def series(x, dtype):
        return np.ascontiguousarray(np.broadcast_to(x, (days,)), dtype=dtype)

    def integer(x):
        if not np.issubdtype(np.asarray(x).dtype, np.integer):
            raise ValueError("expected integer indices")
        return series(x, np.int32)

    k = integer(denom)
    phase = integer(
        (np.arange(days) - start) % sleeves if schedule is None else schedule
    )
    allocation = series(gate, np.float64)
    if (
        (k < 0).any()
        or phase.min() < -1
        or phase.max() >= sleeves
        or not np.isfinite(allocation).all()
        or allocation.min() < 0
        or allocation.max() > 1
    ):
        raise ValueError("invalid daily budget or schedule")
    ids = np.asarray(ranks)
    if not np.issubdtype(ids.dtype, np.integer):
        raise ValueError("rank grid must contain integer security indices")
    if (
        ids.ndim != 2
        or ids.shape[0] != days
        or (ids.size and (ids.min() < -1 or ids.max() >= n))
    ):
        raise ValueError("invalid rank grid")
    if ids.shape[1] > 1 and np.any((ids[:, :-1] == -1) & (ids[:, 1:] >= 0)):
        raise ValueError("eligible names must precede padding")
    ids = np.ascontiguousarray(ids, dtype=np.int32)
    if len(m.planes) != 5:
        raise ValueError("expected open, close, buy, sell and corporate actions")
    planes = [
        np.ascontiguousarray(x, dtype=t)
        for x, t in zip(
            m.planes, [np.float64, np.float64, np.uint8, np.uint8, np.int32]
        )
    ]
    if (
        len(planes) != 5
        or any(x.shape != (days, n) for x in planes[:4])
        or planes[-1].shape[1:] != (3,)
        or ((planes[-1][:, :2] < 0) | (planes[-1][:, :2] >= n)).any()
    ):
        raise ValueError("invalid market planes")
    values = np.full((end - start + 1, len(FIELDS)), np.nan)
    ptr = lambda x: ctypes.c_void_p(x.ctypes.data)
    with tempfile.TemporaryDirectory() as root:
        file = Path(root) / "orders"
        stop = kernel().renew(
            n,
            int(start),
            int(end),
            ids.shape[1],
            ptr(ids),
            *[ptr(x) for x in planes],
            len(planes[-1]),
            hold,
            sleeves,
            ptr(phase),
            ptr(k),
            ptr(allocation),
            *map(ctypes.c_double, (buffer, *fees)),
            ptr(values),
            str(file).encode() if orders else None,
        )
        if not start <= stop <= end + 1:
            raise ArithmeticError(f"book insolvent or invalid at {stop}")
        daily = pd.DataFrame(
            values[: stop - start],
            columns=FIELDS,
            index=m.days[start:stop].rename("date"),
        )
        trace = None
        if orders:
            trace = (
                pd.read_csv(file, names=EVENTS, float_precision="round_trip")
                .query("day<@stop")
                .copy()
            )
            trace["fee_reserve"] = np.where(
                trace.flow > 0, trace.flow * fees[0], -trace.flow * fees[1]
            )
    return daily, trace

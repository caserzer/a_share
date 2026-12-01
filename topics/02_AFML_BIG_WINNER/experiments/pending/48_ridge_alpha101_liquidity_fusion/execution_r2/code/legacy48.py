"""Replay the locked EP46 trade with read-only observation of each day's original intents."""

from f0 import E46, OUT
from pathlib import Path
import inspect
import sys
import numpy as np
import pandas as pd

sys.path.insert(0, str(E46 / "followup_v2/code"))
import yuan_books as y
import yuan_inputs


def legacy_trade():
    # Install observation points in the hash-verified function without changing decisions.
    source = inspect.getsource(y.trade)

    def insert(anchor, line):
        nonlocal source
        assert source.count(anchor) == 1
        source = source.replace(anchor, line + "\n" + anchor)

    insert(
        "        before_stock = defaultdict(int)",
        "        observe_start(day, cash, books)",
    )
    insert(
        "                requested_symbols[j] += diff",
        "                observe_plan(day, p, j, want, value, op[j], due, j in chosen)",
    )
    insert(
        "                can = m.planes[2 if diff > 0 else 3]",
        "                observe_demand(day, p, j, diff, op[j])",
    )
    insert("            previous = nav", "            observe_close(day, cash, books)")
    env = dict(
        vars(y),
        observe_start=observe_start,
        observe_plan=observe_plan,
        observe_demand=observe_demand,
        observe_close=observe_close,
    )
    exec(compile(source, str(Path(y.__file__)), "exec"), env)
    return env["trade"]


def observe_start(day, cash, books):
    for phase, book in enumerate(books):
        states.append((day, phase, cash[phase]))
        for j, (qty, due) in book.items():
            stock.append((day, phase, j, qty, due))


def observe_close(day, cash, books):
    for phase, book in enumerate(books):
        closecash.append((day, phase, cash[phase]))
        closestock.extend((day, phase, j, qty, due) for j, (qty, due) in book.items())


def observe_plan(day, phase, j, want, old, price, due, selected):
    plans.append((day, phase, j, want, old, price, due, selected))


def observe_demand(day, phase, j, diff, price):
    demands.append((day, phase, j, diff, price))


def run():
    global states, stock, plans, demands, closecash, closestock
    m = y.book43.book(False)
    yuan_inputs.save = lambda name, frame: None
    src = y.matrices(m)
    (OUT / "legacy").mkdir(exist_ok=True)
    np.savez_compressed(
        OUT / "legacy/market.npz",
        buy=m.planes[2].astype(bool) & ~src["halted"],
        sell=m.planes[3].astype(bool) & ~src["halted"],
        op=src["open"],
        cl=src["close"],
        star=src["star"],
    )
    r = y.book43.frozen(False)
    f = r.merge(pd.read_parquet(y.RESULT / "scores_h5.parquet"), validate="1:1")
    rr, k, _ = y.book43.pack(m, r, r.R)
    hg = y.target_grid(m, f, "score", "Pool")[0]
    grids = {"Rbuf": (10, k, "ridge", rr), "H5": (5, 10, "exact", hg)}
    native = E46 / "followup_v2/results/E2a/mix/20000000/full"
    checks = []
    for scope, st, en in y.windows(m)[:2]:
        states, stock, plans, demands, closecash, closestock = [], [], [], [], [], []
        dest = OUT / "legacy" / scope
        dest.mkdir(exist_ok=True, parents=True)
        d, o, ac, gaps, sl, alloc = legacy_trade()(
            m,
            src,
            grids,
            scope,
            st,
            en,
            20000000,
            [("Rbuf", 0.7), ("H5", 0.3)],
            "full",
            True,
        )
        assert not gaps, gaps
        for name, actual in [
            ("daily", d),
            ("orders", o),
            ("actions", ac),
            ("sleeves", sl),
            ("allocations", alloc),
        ]:
            ref = (
                pd.read_parquet(native / (name + ".parquet"))
                .query("scope==@scope")
                .drop(columns="scope")
            )
            pd.testing.assert_frame_equal(
                actual.reset_index(drop=True),
                ref.reset_index(drop=True),
                check_exact=True,
                check_dtype=False,
            )
            checks.append((scope, name, len(ref), True))
        for name, data, cols in [
            ("cash", states, "date phase cash_cents"),
            ("stock", stock, "date phase stock shares due"),
            ("close_cash", closecash, "date phase cash_cents"),
            ("close_stock", closestock, "date phase stock shares due"),
            ("plan", plans, "date phase stock target held_value price due chosen"),
            ("demand", demands, "date phase stock signed_value price"),
        ]:
            pd.DataFrame(data, columns=cols.split()).to_parquet(
                dest / (name + ".parquet"), index=False
            )
    pd.Series(m.symbols, name="instrument").to_csv(
        OUT / "legacy/symbols.csv", index_label="stock"
    )
    pd.DataFrame(checks, columns=["segment", "table", "rows", "exact_match"]).to_csv(
        OUT / "legacy_parity.csv", index=False
    )


if __name__ == "__main__":
    run()

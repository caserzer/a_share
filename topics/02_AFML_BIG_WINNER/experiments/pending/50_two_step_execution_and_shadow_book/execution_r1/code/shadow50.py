from collections import defaultdict
from types import SimpleNamespace
import numpy as np
import pandas as pd
from environment50 import EP48, OUT, parent, sys

sys.path.insert(0, str(EP48 / "followup_r1/code"))
import state_books as state  # noqa: E402


def build():
    state.m = parent.Market("300")
    original = parent.frames(state.m)
    static = pd.read_parquet(EP48 / "followup_r1/results/R1_3/scores.parquet")
    state.groups = {}
    for i, frame in static.groupby("entry_idx"):
        ids = state.m.symbols.get_indexer(
            frame.sort_values(["staticQ", "instrument"], ascending=False).instrument
        )
        assert set(ids) == set(original[i].r)
        state.groups[i] = SimpleNamespace(
            **(
                vars(original[i])
                | dict(alpha=list(ids), q={j: k + 1 for k, j in enumerate(ids)})
            )
        )
    assert state.groups.keys() == original.keys()
    state.records = defaultdict(set)
    state.expire = defaultdict(list)
    for events in state.m.actions.values():
        for j, r, *_ in events:
            state.records[r].add(j)
    calendar = pd.read_parquet(
        EP48 / "followup_r1/results/R1_2/M2_liq_band/daily.parquet"
    )
    a, b = calendar.i.iloc[[0, -1]]
    ledger = state.Ledger("M2_liq", a, b)
    rows = [ledger.step(i, policy="band")[0] for i in range(a, b + 1)]
    daily = pd.DataFrame(rows)
    assert daily.date.equals(calendar.date) and len(daily) == 1391
    daily.to_parquet(OUT / "P2/static_band_daily.parquet", index=False)
    pd.DataFrame(ledger.logs, columns=["i", "event", "sleeve", "cents"]).to_parquet(
        OUT / "P2/static_band_transfers.parquet", index=False
    )
    state.groups = original
    dynamic = state.Ledger("M2_liq", a, b)
    replay = pd.DataFrame([dynamic.step(i, policy="band")[0] for i in range(a, b + 1)])
    fields = [
        "nav",
        "cash",
        "stock_value",
        "receivable",
        "ridge_nav",
        "fee",
        "buy",
        "sell",
        "earmarked",
    ]
    errors = (calendar[fields] - replay[fields]).abs().max()
    np.testing.assert_allclose(replay[fields], calendar[fields], rtol=0, atol=1e-7)
    errors.rename("max_abs_error_cny").to_csv(
        OUT / "P2/dynamic_band_parity.csv", index_label="field"
    )


if __name__ == "__main__":
    build()

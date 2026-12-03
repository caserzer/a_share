"""Reconcile the two legs and individual stocks between the common peak and trough."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "execution_r1/code"))
from environment50 import EP48, parent  # noqa: E402
from books50 import Book, load_market, directory  # noqa: E402


def read(path, name):
    return pd.read_parquet(path / (name + ".parquet"))


anchor = EP48 / "followup_r1/results/books/M2_liq/20000000/1"
task = (2000000, "C2_sub", "raw_open", 0, 1, "base")
small = directory(task)
calendar = read(small, "daily").set_index("date")
p, t = calendar.loc[["2021-02-19", "2022-04-26"], "i"]
m = load_market()


def small_legs(sleeves):
    return sleeves.assign(
        leg=np.where(sleeves.p < 2, "ridge", "h5"),
        nav=sleeves.cash + sleeves.earmark + sleeves.receivable + sleeves.stock_value,
    )


def by_leg(df):
    return df.pivot_table(index="i", columns="leg", values="nav", aggfunc="sum")


legs = {
    "200w": by_leg(small_legs(read(small, "sleeves"))),
    "2000w": by_leg(read(anchor, "leg_daily")),
}


def window_rows(name, values):
    weight = values.loc[p] / values.loc[p].sum()
    ret = values.loc[t] / values.loc[p] - 1
    return pd.DataFrame(
        dict(book=name, peak_weight=weight, leg_return=ret, contribution=weight * ret)
    )


stats = pd.concat([window_rows(k, v) for k, v in legs.items()])
stats.to_csv(HERE / "peak_weights_leg_returns.csv")
s, b = [stats[stats.book.eq(k)] for k in legs]
# Symmetric decomposition of a difference in weight times return.
effects = pd.DataFrame(
    dict(
        unit_return_effect_pp=100
        * (s.leg_return - b.leg_return)
        * (s.peak_weight + b.peak_weight)
        / 2,
        weight_drift_effect_pp=100
        * (s.peak_weight - b.peak_weight)
        * (s.leg_return + b.leg_return)
        / 2,
        net_difference_pp=100 * (s.contribution - b.contribution),
    )
)
np.testing.assert_allclose(
    effects.iloc[:, :2].sum(axis=1), effects.net_difference_pp, atol=1e-10
)
effects.to_csv(HERE / "leg_gap_decomposition.csv")


def stock_totals(name):
    if name == "200w":
        h = read(small, "custody").query("@p<=i<=@t").copy()
        h["leg"] = np.where(h.p < 2, "ridge", "h5")
        h["stock_value"] = (h.shares + h.pending) * m.cl[h.i, h.j]
        flows = read(small, "flows").assign(
            leg=lambda x: np.where(x.p < 2, "ridge", "h5")
        )
        acts = read(small, "actions").assign(
            leg=lambda x: np.where(x.p < 2, "ridge", "h5")
        )
        div = acts[acts.kind.eq("entitlement")].rename(columns={"value": "amount"})
    else:
        h = read(anchor, "holdings").query("@p<=i<=@t")
        flows = (
            read(anchor, "allocations")
            .merge(
                read(anchor, "orders")[["i", "j", "price"]],
                on=["i", "j"],
                validate="m:1",
            )
            .rename(columns={"flow": "shares"})
        )
        flows["leg"] = np.where(flows.phase < 10, "ridge", "h5")
        acts = read(anchor, "actions").assign(
            leg=lambda x: np.where(x.phase < 10, "ridge", "h5")
        )
        div = acts[acts.kind.eq("cash_entitlement")]
    assert not acts.query("@p<i<=@t").kind.str.startswith("conversion").any()
    assert h.stock_value.notna().all()
    v = h.groupby(["i", "leg", "j"]).stock_value.sum()
    flows = flows.query("@p<i<=@t").copy()
    flows["cash_flow"] = -flows.shares * flows.price - flows.fee
    pnl = (
        v.loc[t]
        .sub(v.loc[p], fill_value=0)
        .add(flows.groupby(["leg", "j"]).cash_flow.sum(), fill_value=0)
        .add(div.query("@p<i<=@t").groupby(["leg", "j"]).amount.sum(), fill_value=0)
    )
    np.testing.assert_allclose(
        pnl.groupby(level="leg").sum(),
        legs[name].loc[t] - legs[name].loc[p],
        rtol=0,
        atol=1e-6,
    )
    counts = (
        v.loc[p : t - 1].groupby(level=["i", "leg"]).size().groupby(level="leg").mean()
    )
    weights = v.div(v.groupby(level=["i", "leg"]).transform("sum"))
    top5 = (
        weights.groupby(level=["i", "leg"])
        .agg(lambda x: x.nlargest(5).sum())
        .loc[p : t - 1]
        .groupby(level="leg")
        .mean()
    )
    fees = flows.groupby("leg").fee.sum()
    return (pnl * 100 / legs[name].loc[p].sum()).rename(name), pd.DataFrame(
        dict(
            book=name,
            mean_names=counts,
            mean_top5_weight_in_stocks=top5,
            fees_pp=100 * fees / legs[name].loc[p].sum(),
        )
    )


a, ac = stock_totals("200w")
b, bc = stock_totals("2000w")
stocks = (
    pd.concat([a, b], axis=1)
    .fillna(0)
    .assign(gap_pp=lambda x: x["200w"] - x["2000w"])
    .reset_index()
)
stocks["instrument"] = m.symbols[stocks.j]
stocks.sort_values(["leg", "gap_pp"]).to_csv(HERE / "stock_gap_pp.csv", index=False)
pd.concat([ac, bc]).to_csv(HERE / "window_concentration_fees.csv")

# Same C2 rules on the 20m budget. Start at the original segment origin and retain
# the original terminal calendar so that no holding is forced to mature at the trough.
ctrl = Book(m, parent.frames(m), (20000000, *task[1:]))
for i in range(ctrl.a, t + 1):
    ctrl.step(i)
sleeves = pd.DataFrame(
    ctrl.log["sleeves"], columns="i p cash earmark receivable stock_value".split()
)
controls = [window_rows("2000w_C2_sub_phase0", by_leg(small_legs(sleeves)))]
for ph in range(5):
    path = directory((*task[:3], ph, *task[4:]))
    controls.append(
        window_rows(f"200w_C2_sub_phase{ph}", by_leg(small_legs(read(path, "sleeves"))))
    )
pd.concat(controls).to_csv(HERE / "same_window_controls.csv")

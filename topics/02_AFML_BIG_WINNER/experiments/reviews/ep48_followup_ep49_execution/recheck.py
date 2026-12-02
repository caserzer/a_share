"""Reproduce the calculations in the review from the sealed EP48/49 outputs."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd

PENDING = Path(__file__).resolve().parents[2] / "pending"
EP48 = PENDING / "48_ridge_alpha101_liquidity_fusion/followup_r1/results"
EP49 = PENDING / "49_small_capital_sleeve_concentration/execution_r1"
sys.path.insert(0, str(EP49 / "code"))
from evaluate49 import OUT, contrasts, full_index, parent  # noqa: E402
from evaluate48 import paired_risk  # noqa: E402


def book(arm, capital, segment, name):
    path = OUT / "arms" / arm / str(capital) / "base/0" / str(segment)
    return pd.read_parquet(path / (name + ".parquet"))


def month_pairs(months):
    comparisons = [
        (5_000_000, "C5_raw", 20_000_000, "M2_liq"),
        (5_000_000, "C5_sub", 20_000_000, "M2_liq"),
        (5_000_000, "C5_raw", 5_000_000, "M2_liq"),
        (5_000_000, "C5_sub", 5_000_000, "M2_liq"),
        (2_000_000, "C2_sub", 20_000_000, "M2_liq"),
        (2_000_000, "C5_sub", 2_000_000, "C2_sub"),
    ]
    rows = []
    keys = ["segment", "month"]
    for cap, arm, other_cap, other in comparisons:
        test = months.query("capital == @cap and arm == @arm")
        ref = months.query("capital == @other_cap and arm == @other")
        grid = (
            test[keys + ["net"]]
            .merge(
                ref[keys + ["net"]], on=keys, validate="1:1", suffixes=("_test", "_ref")
            )
            .rename(columns={"segment": "stage"})
        )
        assert grid.groupby("stage").size().tolist() == [49, 18]
        grid["delta"] = grid.net_test - grid.net_ref
        rows.extend(contrasts(f"{cap} {arm} minus {other_cap} {other}", grid))
    return pd.DataFrame(rows).query("stage == 'all'").drop(columns=["stage", "dropped"])


def sub_ir_difference(months):
    benchmark = full_index()
    returns = []
    for arm in ["C5_sub", "C2_sub"]:
        for segment in [1, 2]:
            daily = book(arm, 2_000_000, segment, "daily").iloc[:-1].copy()
            daily.index = pd.to_datetime(daily.date)
            index = benchmark.reindex(daily.index)
            assert index.notna().all()
            active = daily.nav.pct_change() - index.pct_change()
            returns.append(
                active.rename("active").reset_index().assign(arm=arm, segment=segment)
            )
    comparisons = paired_risk(
        pd.concat(returns), months.query("capital == 2000000"), "C5_sub", "C2_sub"
    )
    return pd.DataFrame(
        comparisons,
        columns=[
            "test",
            "control",
            "stage",
            "metric",
            "days",
            "difference",
            "lo",
            "hi",
        ],
    ).query("stage == 'all'")


def rotation_inventory(arm):
    capital = 5_000_000
    daily = book(arm, capital, 1, "daily")
    selected = book(arm, capital, 1, "selections")[["i", "phase"]].drop_duplicates()
    sleeves = book(arm, capital, 1, "sleeves")
    sleeves.i += 1  # Put the prior close on its order date.
    sample = selected.merge(sleeves, on=["i", "phase"], validate="1:1")
    holding_period = np.where(sample.phase < 5, 10, 5)
    sample = sample.loc[sample.i >= daily.i.min() + holding_period].copy()
    weight = sample.stock_value / sample[
        ["stock_value", "cash", "receivable", "earmark"]
    ].sum(axis=1)
    alloc = book(arm, capital, 1, "allocations")
    directions = (
        alloc.assign(buy=alloc.flow > 0, sell=alloc.flow < 0)
        .groupby(["i", "phase"])[["buy", "sell"]]
        .any()
    )
    both = (directions.buy & directions.sell).reindex(
        pd.MultiIndex.from_frame(sample[["i", "phase"]]), fill_value=False
    )
    return dict(
        arm=arm,
        rotations=len(sample),
        mean_stock=weight.mean(),
        median_stock=weight.median(),
        at_least_95pct=int(weight.ge(0.95).sum()),
        buy_and_sell=int(both.sum()),
        max_daily_stock=(daily.stock_value / daily.nav).max(),
    )


def missing_days():
    missing = pd.concat(
        [
            pd.read_parquet(EP48 / f"P1_1/unexplained/M2_liq_{seg}.parquet")
            for seg in [1, 2]
        ]
    ).query("method == 'monthly_drift'")
    legs = pd.read_parquet(EP48 / "P1_2/daily_legs.parquet")
    d = missing.merge(legs, on=["arm", "segment", "i"], validate="1:1")
    assert len(d) == 322
    d["ridge_contribution"] = d.ridge_weight * d.active_ridge
    d["h5_contribution"] = d.h5_weight * d.active_h5
    np.testing.assert_allclose(
        d.ridge_contribution + d.h5_contribution, d.active, atol=1e-12, rtol=0
    )
    return d[
        ["ridge_contribution", "h5_contribution", "active", "fixed_active", "drift"]
    ].sum()


def security_months(market, months, arm, segment):
    capital = 5_000_000
    daily = book(arm, capital, segment, "daily").set_index("i")
    held = book(arm, capital, segment, "custody")
    held["mark"] = market.cl[held.i, held.j]
    terminal = held.i == daily.index[-1]
    held.loc[terminal, "mark"] = market.op[held.i[terminal], held.j[terminal]]
    assert np.isfinite(held.mark).all()
    stock = ((held.shares + held.pending) * held.mark).groupby([held.i, held.j]).sum()
    # Sparse custody records omit securities with no inventory on that day.
    stock = stock.unstack(fill_value=0).reindex(daily.index, fill_value=0)
    orders = book(arm, capital, segment, "orders")
    cash_flow = -(
        orders.external * orders.price
        + orders.commission
        + orders.transfer
        + orders.stamp
    )
    cash_flow = cash_flow.groupby([orders.i, orders.j]).sum()
    entitlements = book(arm, capital, segment, "actions").query(
        "kind == 'cash_entitlement'"
    )
    cash_flow = cash_flow.add(
        entitlements.groupby(["i", "j"]).amount.sum(), fill_value=0
    )
    pnl = (stock - stock.shift(1, fill_value=0)).add(
        cash_flow.unstack(fill_value=0).reindex(daily.index, fill_value=0), fill_value=0
    )
    nav_change = daily.nav.diff()
    nav_change.iloc[0] = daily.nav.iloc[0] - capital
    np.testing.assert_allclose(pnl.sum(axis=1), nav_change, atol=0.004999, rtol=0)
    grid = months.query(
        "capital == @capital and arm == @arm and segment == @segment"
    ).set_index("month")
    dates = daily.date.str[:7]
    start_nav = daily.nav.shift(1).groupby(dates).first().loc[grid.index]
    contributions = (
        pnl.iloc[:-1].groupby(dates).sum().loc[grid.index].div(start_nav, axis=0)
    )
    np.testing.assert_allclose(contributions.sum(axis=1), grid.net, atol=1e-11, rtol=0)
    return contributions


def substitution(months):
    market = parent.Market("300")
    monthly_differences = []
    rejections = []
    for seg in [1, 2]:
        with_sub = security_months(market, months, "C5_sub", seg)
        raw = security_months(market, months, "C5_raw", seg)
        monthly_differences.append(with_sub.subtract(raw, fill_value=0))
        rejections.append(book("C5_sub", 5_000_000, seg, "skipped"))
    differences = pd.concat(monthly_differences).fillna(0)
    assert len(differences) == 67
    bp = differences.mean() * 10_000
    counts = pd.concat(rejections).groupby("j").size().rename("rejections")
    symbols = pd.read_csv(OUT / "symbols.csv").set_index("j").instrument
    skipped = pd.concat([counts, symbols, bp.rename("bp_per_month")], axis=1).loc[
        counts.index
    ]
    return skipped, bp.drop(counts.index).sum(), bp.sum()


if __name__ == "__main__":
    data = pd.read_csv(OUT / "months.csv").query("phase == 0 and variant == 'base'")
    print(month_pairs(data).to_string(index=False))
    print(sub_ir_difference(data).to_string(index=False))
    print(
        pd.DataFrame(
            [rotation_inventory(arm) for arm in ["C5_sub", "C5_sealed", "C5_full"]]
        ).to_string(index=False)
    )
    print("EP48 missing-date arithmetic return contributions")
    print(missing_days().to_string())
    skipped, other_bp, total_bp = substitution(data)
    print(skipped.to_string(index=False))
    print(
        f"Other securities {other_bp:.6f} bp/month; account difference {total_bp:.6f} bp/month"
    )

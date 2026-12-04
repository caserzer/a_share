"""Synthetic market windows and ledgers for the pre-execution audits."""

from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from diagnostics53 import (DAILY, STOCK_TABLES, assert_continuous_prefix, assert_static_parity,
                           entry_lot_outcomes, external_buy_lot_cny, quarter_windows, stock_friction)


def test_recovered_quarter_and_decline_across_boundary_are_visible():
    index = pd.to_datetime(["2021-12-31", "2022-01-03", "2022-03-31", "2022-04-01", "2022-04-26", "2022-06-30"])
    levels = pd.Series([100, 110, 105, 106, 95, 107], index=index)
    quarters, cross = quarter_windows(levels, index[1], index[-1], [], 0.08)
    second = quarters.iloc[1]
    assert not second.negative and second.deep
    assert second.trough == index[4] and second.peak == index[3]
    assert len(cross) == 1
    assert cross.iloc[0].peak == index[1] and cross.iloc[0].trough == index[4]


def test_cross_quarter_threshold_and_ties_with_partial_quarters():
    index = pd.to_datetime(["2021-12-31", "2022-01-11", "2022-02-01", "2022-03-31", "2022-04-01", "2022-04-05"])
    levels = pd.Series([99, 100, 100, 96, 92, 92], index=index)
    quarters, cross = quarter_windows(levels, index[1], index[-1], ["2022Q1", "2022Q2"])
    assert not quarters.deep.any() and quarters.partial.all()
    assert len(cross) == 1 and cross.iloc[0].partial
    assert cross.iloc[0].peak == index[2] and cross.iloc[0].trough == index[4]


def test_friction_uses_stock_cash_and_distinct_buy_and_two_sided_denominators():
    sleeves = pd.DataFrame([[1, 4., 6., 5., 85.], [2, 5., 5., 20., 70.]],
                           columns=["i", "cash", "earmark", "receivable", "stock_value"])
    daily = pd.DataFrame([[1, 1800, 2000, 1, 4], [2, 0, 0, 0, 0]],
                         columns=["i", "matched", "plan", "min_triggers", "trades"])
    orders = pd.DataFrame([[1, "buy_close", 10, 100, 80], [1, "sell_close", 10, 100, 100]],
                          columns=["i", "clock", "reference", "plan", "filled"])
    metrics = stock_friction(sleeves, daily, orders)
    assert metrics == dict(stock_cash_rate=.10, stock_all_plan_fill=.90, stock_buy_plan_fill=.80,
                           stock_min_commission_rate=.25)
    zeros = stock_friction(sleeves.tail(1), daily.tail(1), orders.iloc[:0])
    assert zeros == dict(stock_cash_rate=.10, stock_all_plan_fill=None, stock_buy_plan_fill=None,
                         stock_min_commission_rate=None)


def frames(asset, drift=False):
    stock = pd.DataFrame([[i, str(i), 4_000_000., 2_000_000., 0., 2_000_000., 0., 0., 0., 0, 0]
                          for i in range(3)], columns=DAILY)
    whole = stock.copy()
    whole["nav"] += 1_000_000
    if asset == "CASH":
        whole["cash"] += 1_000_000
    else:
        whole["etf_value"] = 1_000_000
    result = {"daily": whole, "stock_daily": stock, "corridor": pd.DataFrame(
        {"i": range(3), "ridge_cents": [70, 65, 70], "h5_cents": [30, 35, 30], "trigger": [False, True, False]})}
    for name in (*STOCK_TABLES, "corridor_tranches"):
        result[name] = pd.DataFrame({"i": range(3), "shares": [1, 2, 3]})
    if asset != "CASH":
        result["treasury_positions"] = pd.DataFrame({"i": range(3), "units": [100] * 3})
    if drift:
        result["corridor"]["trigger"] = False
        if asset == "CASH":
            del result["stock_daily"]
    return result


def test_parity_is_inclusive_and_keeps_post_trigger_row_test():
    assets = ["CASH", "BOND", "MIX"]
    new = {a: frames(a) for a in assets}
    old = {a: frames(a, drift=True) for a in assets}
    old["BOND"]["daily"].loc[2, "nav"] -= 200  # After the trigger, the drift comparator can diverge.
    calendar = new["CASH"]["stock_daily"][["i", "date"]]
    assert_static_parity(new, old, calendar=calendar)
    old["BOND"]["daily"].loc[1, "fee"] += .01
    with pytest.raises(ValueError, match="whole before trigger"):
        assert_static_parity(new, old, calendar=calendar)
    old["BOND"]["daily"].loc[1, "fee"] = 0
    new["MIX"]["custody"].loc[2, "shares"] += 1
    with pytest.raises(ValueError, match="stock/custody"):
        assert_static_parity(new, old, calendar=calendar)


def test_without_a_trigger_the_terminal_is_checked():
    assets = ["CASH", "BOND", "MIX"]
    new = {a: frames(a) for a in assets}
    old = {a: frames(a, drift=True) for a in assets}
    for book in new.values():
        book["corridor"]["trigger"] = False
        book["corridor"]["ridge_cents"] = 70
        book["corridor"]["h5_cents"] = 30
    old["MIX"]["treasury_positions"].loc[2, "units"] += 1
    with pytest.raises(ValueError, match="fund holdings"):
        assert_static_parity(new, old, calendar=new["CASH"]["stock_daily"][["i", "date"]])


def test_missing_first_instruction_is_detected_from_leg_navs():
    assets = ["CASH", "BOND", "MIX"]
    new = {a: frames(a) for a in assets}
    for book in new.values():
        book["corridor"]["trigger"] = False
    with pytest.raises(ValueError, match="first recorded instruction"):
        assert_static_parity(new, {a: frames(a, drift=True) for a in assets}, calendar=new["CASH"]["daily"][["i", "date"]])


def test_crossing_taxonomy_applies_lots_to_external_buy_demand_even_if_nothing_filled():
    # EP47 split_order crosses 63 shares internally; its broker net buy of 68 is below one lot.
    assert external_buy_lot_cny(131, 63, 0, 10.) == 680
    assert external_buy_lot_cny(212, 63, 100, 10.) == 490
    assert external_buy_lot_cny(63, 131, 0, 10.) == 0
    assert external_buy_lot_cny(63, 163, -100, 10.) == 0


def test_partial_exits_and_accrued_dividend_produce_one_original_lot_observation():
    columns = ["actual_buy_session", "share_change_including_pending", "buy_cost_cents", "net_cashflow_cents", "unpriced_rights_change"]
    events = pd.DataFrame([
        (1, 100, 1000, -1000, 0), (1, -40, 0, 440, 0), (1, 0, 0, 0, 1), (1, 0, 0, 20, -1),
        (1, -60, 0, 720, 0), (1, 0, 0, 0, 0),  # Payment settles the previously priced right.
        (3, 100, 1500, -1500, 0), (3, -90, 0, 900, 0),
        (5, 100, 800, -800, 0), (5, -100, 0, 800, 1),
    ], columns=columns).assign(phase=0, leg="h5", sleeve=1, instrument="A")
    lots = entry_lot_outcomes(events).set_index("actual_buy_session")
    assert list(lots.closed) == [True, False, False]
    assert lots.closed_return.dropna().to_dict() == {1: .18}
    assert lots.at[3, "remaining_shares"] == 10


def test_extended_replay_must_match_including_safe_close_but_can_diverge_afterwards():
    new, old = frames("CASH"), frames("CASH")
    for book in (new, old):
        book["daily"]["date"] = ["2026-09-17", "2026-09-18", "2026-09-21"]
    new["custody"].loc[2, "shares"] = 300
    assert_continuous_prefix(new, old)
    new["custody"].loc[1, "shares"] = 200
    with pytest.raises(ValueError, match="continuous/custody"):
        assert_continuous_prefix(new, old)

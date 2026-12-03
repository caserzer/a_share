from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from accounting51 import bucket_attribution, full_absolute_mdd, path_drawdown  # noqa: E402
from band51 import (
    ROOT,
    CorridorTransferState,
    clear_capped_raw_open,
    clock50,
    corridor_leg_cents,
    freeze_capped_proxy_buys,
    frequency_activity,
    new_instruction_day,
)  # noqa: E402


@pytest.fixture(scope="module")
def broker():
    directory = ROOT.parent / "49_small_capital_sleeve_concentration/execution_r1/code"
    sys.path.insert(0, str(directory))
    from portfolio49 import open_clear

    return open_clear(0.0003)


def open_book(pos, cash, px, intents):
    pos = np.array(pos, dtype=int)
    return dict(
        intents={j: np.array(v, dtype=float) for j, v in intents.items()},
        pos=pos,
        cash=np.array(cash, dtype=float),
        px=np.array(px, dtype=float),
        buy=np.ones(len(px), dtype=bool),
        sell=np.ones(len(px), dtype=bool),
        star=np.zeros(len(px), dtype=bool),
        date="2023-06-30",
        symbols=[str(j) for j in range(len(px))],
    )


def capped(broker, book, limit, *, pending=None, signal_inventory=None):
    return clear_capped_raw_open(
        broker,
        **book,
        limit_cents=limit,
        pending=np.zeros_like(book["pos"]) if pending is None else pending,
        signal_inventory=book["pos"] if signal_inventory is None else signal_inventory,
    )


@pytest.mark.parametrize(
    ("shares", "buy", "limit", "pct", "ext"),
    [(200, 160, 160000, 62, -100), (150, 100, 100000, 50, -100)],
)
def test_raw_odd_cross_final_inventory_and_single_booked_cash(
    broker, shares, buy, limit, pct, ext
):
    book = open_book([[shares], [0]], [0, 2500], [10], {0: [-shares, buy]})
    result = capped(broker, book, limit)
    assert result.decision.scale_pct == pct
    assert result.decision.native_stock_cents == shares * 1000
    assert result.clearing[1][0][1].sum() == ext
    assert result.decision.selected_stock_cents == (shares + ext) * 1000 <= limit
    assert result.preview_sold_by_security == {0: shares}
    flow, _, _, fees = result.clearing[1][0]
    assert result.selected_sold_by_security == {0: -flow[0]}
    np.testing.assert_allclose(result.clearing[0], book["cash"] - flow * 10 - fees)
    np.testing.assert_array_equal(book["intents"][0], [-shares, buy])


def test_raw_fully_crossed_and_fractional_multisleeve_identity(broker):
    for book in [
        open_book([[200], [0]], [0, 2500], [10], {0: [-200, 200]}),
        open_book([[0], [0]], [900, 900], [10], {0: [50.6, 49.6]}),
    ]:
        original = broker(**book)
        result = capped(broker, book, 200000)
        assert result.decision.scale_pct == 100
        np.testing.assert_array_equal(result.clearing[0], original[0])
        for actual, expected in zip(result.clearing[1][0], original[1][0], strict=True):
            np.testing.assert_array_equal(actual, expected)
    assert sum(result.clearing[1][0][1]) == 100


def test_raw_nonmonotone_stock_with_cash_feedback(broker):
    book = open_book(
        [[150, 0], [0, 0]], [500, 2000], [10, 12], {0: [-150, 75], 1: [150, 0]}
    )

    def stock_for(intents, scale):
        req = {
            j: np.minimum(v, 0) + np.maximum(v, 0) * scale for j, v in intents.items()
        }
        _, fills, _ = broker(**(book | {"intents": req}))
        return 150000 + sum(
            round(ext.sum() * book["px"][j] * 100)
            for j, (_, ext, _, _) in fills.items()
        )

    assert [stock_for(book["intents"], s) for s in [2 / 3, 0.68, 1.0]] == [
        170000,
        150000,
        270000,
    ]
    admitted = broker(**book)[2]
    pct = max(p for p in range(101) if stock_for(admitted, p / 100) <= 150000)
    result = capped(broker, book, 150000)
    assert result.decision.scale_pct == pct
    assert result.decision.selected_stock_cents == stock_for(admitted, pct / 100)


def test_raw_retained_reduction_signal_inventory_and_passive_breach(broker):
    book = open_book([[300, 0]], [8000], [10, 12], {0: [-250], 1: [300]})
    # Eligible retained-seat reduction is 100. Another 40 pending shares cannot be sold.
    result = capped(
        broker,
        book,
        150000,
        signal_inventory=np.array([[100, 0]]),
        pending=np.array([[40, 0]]),
    )
    assert (
        result.preview_sold_by_security == result.selected_sold_by_security == {0: 100}
    )
    assert result.decision.scale_pct == 0
    assert result.decision.selected_stock_cents == 240000
    assert result.decision.passive_excess_cents == 90000
    book["sell"][0] = False
    assert capped(broker, book, 0).decision.passive_excess_cents == 300000


def test_raw_unquotable_buy_excluded_and_missing_custody_mark_blocks(broker):
    book = open_book([[0, 0]], [8000], [10, 12], {0: [100], 1: [300]})
    book["buy"][1] = False
    assert capped(broker, book, 100000).decision.eligible_buy_principal_cents == 100000
    book["intents"].pop(1)
    book["px"][1] = np.nan
    with pytest.raises(ValueError, match="mark"):
        capped(broker, book, 100000, pending=np.array([[0, 5]]))


def test_raw_real_retained_seat_reduces_without_an_expiring_sell_obligation(broker):
    from portfolio49 import targets

    book = open_book([[300, 0]], [1000], [10, 10], {})
    choices = {0: (10, 2, [(0, 1), (1, 2)])}
    _, book["intents"], _ = targets(
        choices,
        book["pos"],
        np.array([[1, 1]]),
        1,
        book["cash"],
        np.zeros(1),
        np.zeros_like(book["pos"]),
        book["px"],
        book["buy"],
        book["sell"],
        book["date"],
        0.0003,
    )
    assert book["intents"][0][0] < -100
    result = capped(broker, book, 0)
    assert (
        result.preview_sold_by_security == result.selected_sold_by_security == {0: 100}
    )
    assert (
        result.decision.scale_pct == 0
        and result.decision.passive_excess_cents == 200000
    )


def test_raw_unfundable_sale_preview_does_not_change_an_admissible_native_cross(broker):
    book = open_book([[1], [0]], [0, 10], [1], {0: [-1, 1]})
    result = capped(broker, book, 100)
    assert result.preview_sold_by_security is None
    assert result.decision.scale_pct == 100
    assert result.selected_sold_by_security == {0: 1}


def test_raw_unfunded_fractional_want_does_not_take_other_sleeve_quota(broker):
    book = open_book([[0, 0], [0, 0]], [0, 5000], [10, 10], {0: [75, 0], 1: [0, 300]})
    result = capped(broker, book, 100000)
    assert result.decision.eligible_buy_principal_cents == 300000
    assert result.decision.selected_stock_cents == 100000
    assert result.clearing[1][1][0].tolist() == [0, 100]


def test_proxy_fractional_buy_identity_and_actual_settlement():
    v1 = clock50._v1()
    cash = (80000, 80000)
    native = v1.freeze_step2_confirmed_cash_buys(
        confirmed_cash_cents=cash,
        post_sell_holdings={},
        seats=[v1.Step2SeatTarget(0, 0, 50600), v1.Step2SeatTarget(1, 0, 49600)],
        sizing_ref_price_cents={0: 1000},
        buy_limit_cents={0: 1010},
        star_mask={0: False},
        instrument_code={0: "A"},
        trade_date="2023-06-30",
    )
    snapshot = dict(
        post_sell_holdings={},
        pending_holdings={},
        close_cents={0: 1000},
        star_mask={0: False},
    )
    chosen, audit = freeze_capped_proxy_buys(
        native, cash, limit_cents=100000, **snapshot
    )
    assert chosen is native and audit.scale_pct == 100
    assert audit.selected_stock_cents == 100000 < audit.eligible_buy_principal_cents
    filled = v1.settle_step2_buys(
        chosen,
        confirmed_cash_cents=cash,
        post_sell_holdings={},
        can_buy={0: True},
        star_mask={0: False},
        exec_price_cents={0: 1000},
    )
    assert filled.external_bought_shares == {0: 100}
    assert sum(filled.ending_holdings.values()) == 100
    with pytest.raises(ValueError, match="closing marks"):
        freeze_capped_proxy_buys(
            native, cash, limit_cents=100000, **(snapshot | {"close_cents": {0: 999}})
        )


def test_proxy_cashless_locked_and_unquotable_stay_in_original_plan_only():
    cash, held = (0, 405000), {(0, 2): 200}
    stars = dict.fromkeys(range(4), False)
    native = clock50._freeze_close_buys(
        "C_2step_proxy",
        cash,
        (0, 0),
        held,
        {},
        [
            clock50.SleeveRotationChoice(0, 10, 1, (0,)),
            clock50.SleeveRotationChoice(1, 5, 2, (1, 3)),
        ],
        {},
        dict.fromkeys(range(4), 1000),
        {0: 1100, 1: 1100},
        stars,
        {j: str(j) for j in range(4)},
        "2023-06-30",
        0.0003,
        2,
    )
    assert native.planned_buy_shares[0] == 200 and native.planned_buy_shares[3] > 200
    assert [o.security for o in native.orders] == [1]
    snapshot = dict(
        post_sell_holdings=held,
        pending_holdings={},
        close_cents=dict.fromkeys(stars, 1000),
        star_mask=stars,
    )
    chosen, audit = freeze_capped_proxy_buys(
        native, cash, limit_cents=305000, **snapshot
    )
    assert chosen.planned_buy_shares == native.planned_buy_shares
    assert chosen.plan_ref_cents == native.plan_ref_cents
    assert audit.eligible_buy_principal_cents == 202000
    assert (
        audit.selected_buy_principal_cents == 101000
        and audit.selected_stock_cents == 300000
    )
    assert chosen.orders[0].external_by_sleeve == (0, 100)
    assert 101000 < chosen.reserved_cents[1] <= cash[1]
    # Even with the same native buy book, the extra unlisted 20 shares use the headroom.
    stopped, passive = freeze_capped_proxy_buys(
        native,
        cash,
        limit_cents=210000,
        **(snapshot | {"pending_holdings": {(0, 2): 20}}),
    )
    assert passive.scale_pct == 0 and passive.passive_excess_cents == 10000
    assert not stopped.orders and stopped.reserved_cents == (0, 0)


def test_proxy_binding_pooled_allocation_star_protection_and_minimum_fee():
    v1 = clock50._v1()
    cash = (300000, 300000)
    native = v1.freeze_step2_confirmed_cash_buys(
        confirmed_cash_cents=cash,
        post_sell_holdings={},
        seats=[v1.Step2SeatTarget(p, 0, 125000) for p in range(2)],
        sizing_ref_price_cents={0: 1000},
        buy_limit_cents={0: 1010},
        star_mask={0: True},
        instrument_code={0: "A"},
        trade_date="2023-06-30",
    )
    snapshot = dict(
        post_sell_holdings={},
        pending_holdings={},
        close_cents={0: 1000},
        star_mask={0: True},
    )
    chosen, audit = freeze_capped_proxy_buys(
        native, cash, limit_cents=203010, **snapshot
    )
    assert audit.scale_pct == 80 and chosen.orders[0].external_by_sleeve == (100, 100)
    assert chosen.reserved_cents == tuple(
        v1._buy_order_reserve(
            (100, 100), 1010, native.trade_date, native.commission_rate
        )
    )
    below_minimum, _ = freeze_capped_proxy_buys(
        native, cash, limit_cents=201999, **snapshot
    )
    assert not below_minimum.orders


def ledger(ridge, h5, reserve, flows=None):
    x = pd.DataFrame(
        dict(ridge_nav=ridge, h5_nav=h5, reserve_nav=reserve),
        index=pd.date_range("2021-02-19", periods=len(ridge)),
    )
    return x.assign(nav=x.sum(axis=1), net_to_ridge=0 if flows is None else flows)


def test_three_buckets_empty_leg_and_drawdown_sign():
    candidate = ledger([350, 315], [0, 0], [150, 150])
    reference = ledger([350, 315], [150, 120], [0, 0])
    effects = bucket_attribution(candidate, reference).droplevel(0)
    assert effects.candidate_contribution.sum() == pytest.approx(-0.07)
    assert effects.candidate_weight_on_base.sum() == pytest.approx(1)
    assert np.isnan(effects.at["h5", "candidate_leg_return"])
    assert effects.at["h5", "rate_effect"] == 0
    assert effects.at["h5", "weight_effect"] == pytest.approx(0.06)
    assert effects.at["h5", "extra_depth"] == pytest.approx(-0.06)
    assert effects.at["reserve", "candidate_leg_return"] == 0
    reverse = bucket_attribution(reference, candidate).droplevel(0)
    np.testing.assert_allclose(reverse.weight_effect, -effects.weight_effect)
    with pytest.raises(ValueError, match="reconcile"):
        bucket_attribution(candidate.assign(reserve_nav=0), reference)
    with pytest.raises(ValueError, match="fund change"):
        bucket_attribution(
            candidate.assign(nav=candidate.nav + [0.003, -0.003]), reference
        )


def test_daily_attribution_uses_each_funds_own_peak_and_transfers():
    c = ledger([350, 450, 399], [150, 105, 90], [0, 0, 0], [0, 10, 0])
    r = ledger([350, 260, 302], [150, 145, 160], [0, 0, 0], [0, -15, 0])
    daily = bucket_attribution(c, r, daily=True)
    window = bucket_attribution(c, r).droplevel(0)
    np.testing.assert_allclose(
        daily.groupby("leg").return_gap.sum().reindex(window.index), window.return_gap
    )
    np.testing.assert_allclose(
        daily.rate_effect + daily.weight_effect, daily.return_gap
    )
    assert window.return_gap.sum() == pytest.approx((489 - 462) / 500)
    assert daily.loc[(c.index[2], "ridge"), "reference_weight_on_base"] == 260 / 500


def test_mid_window_first_funding_keeps_actual_pnl():
    c = ledger([100, 50, 50], [0, 50, 60], [0, 0, 0], [0, -50, 0])
    r = ledger([100, 100, 100], [0, 0, 0], [0, 0, 0])
    x = bucket_attribution(c, r).droplevel(0)
    assert x.at["h5", "midperiod_funding_residual"] == pytest.approx(0.10)
    assert x.at["h5", "rate_effect"] == x.at["h5", "weight_effect"] == 0
    assert x.at["h5", "return_gap"] == x.at["h5", "midperiod_funding_residual"]


def test_native_cent_rounding_order_and_new_instruction_events():
    cash = np.array([1.004, 1.004, 1.004, 1.004])
    zero = np.zeros_like(cash)
    assert corridor_leg_cents(cash, zero, zero, zero, 2) == (201, 201)
    cash = np.array([1.004, 1.004])
    assert sum(corridor_leg_cents(cash, zero[:2], zero[:2], zero[:2], 1)) == 200
    assert round(sum(cash) * 100) == 201
    old = CorridorTransferState(direction="ridge_to_h5", remaining_cents=60)
    assert not new_instruction_day(
        old, replace(old, remaining_cents=40), 20, ordinary_close=True
    )
    assert new_instruction_day(
        old, replace(old, remaining_cents=15), 60, ordinary_close=True
    )
    assert new_instruction_day(
        old, replace(old, direction="h5_to_ridge"), 5, ordinary_close=True
    )
    assert not new_instruction_day(
        old, CorridorTransferState(), 60, ordinary_close=True
    )
    assert not new_instruction_day(old, old, 60, ordinary_close=False)


def test_year_first_frequency_denominator_is_prior_own_close():
    dates = pd.to_datetime(["2021-12-30", "2021-12-31", "2022-01-04"])
    ordinary = pd.DataFrame(
        dict(
            nav=[100, 200, 120],
            withheld_cents=[100, 0, 1000],
            trigger=[False, True, False],
        ),
        index=dates,
    )
    activity = frequency_activity(ordinary, 50)
    assert activity.withheld_turnover.tolist() == pytest.approx([0.02, 0, 0.05])
    assert activity.loc["2022"].trigger_days.sum() == 0


@pytest.mark.parametrize(
    ("terminal", "depth", "recovered"), [(40, 0.6, False), (100, 0.2, True)]
)
def test_terminal_absolute_mdd_new_low_or_recovery(terminal, depth, recovered):
    dates = pd.to_datetime(["2026-10-08", "2026-10-09"])
    nav = pd.Series([90, 80], index=dates)
    full = full_absolute_mdd(100, nav, "2026-10-12", terminal)
    assert full.valuations == 4 and full.depth == pytest.approx(depth)
    assert full.peak == pd.Timestamp("2026-10-08 09:30")
    assert full.cutoff == pd.Timestamp("2026-10-12 09:30")
    assert (
        (full.recovery == full.cutoff)
        if recovered
        else (full.trough == full.cutoff and full.recovery is None)
    )
    common = path_drawdown(nav / pd.Series([100, 100], index=dates))
    assert common.valuations == 2 and common.depth == pytest.approx(1 - 80 / 90)

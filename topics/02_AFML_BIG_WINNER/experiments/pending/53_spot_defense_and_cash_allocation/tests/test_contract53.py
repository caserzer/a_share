"""Preregistration fixtures use synthetic money or sealed calendars, never EP53 returns."""

from importlib import import_module
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
import sys

import numpy as np
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((ROOT / "config.yaml").read_text())
sys.path.insert(0, str(ROOT / "code"))
sys.path.insert(0, str((ROOT / CONFIG["sources"]["ep51_band"]).parent))

from contract53 import BY_LEG, BY_SLEEVE, ParkingState, ep50, initial_sleeves, parking_open, weighted_corridor_tranche
from books53 import CashReturnBook, StaticStockBook, rt
from band51 import CorridorTransferState, close_instruction
from followup_contract import withhold_and_split_tranche

check_registry = import_module("53_spot_defense_and_cash_allocation.code.verify_registration").check_registry


def test_inventory_and_direct_controls():
    assert check_registry(CONFIG) == dict(static_matrix=12, full_stock_control=2, parking=4, total=18)
    contrasts = CONFIG["contrasts"]
    for schedule in ("R5", "R10"):
        assert [schedule + "_BOND", schedule + "_CASH"] in contrasts["defense_asset"]
        assert [schedule + "_MIX", schedule + "_CASH"] in contrasts["defense_asset"]
    for asset, drift in (("CASH", "C04"), ("BOND", "F01"), ("MIX", "F04")):
        assert ["R10_" + asset, "R5_" + asset] in contrasts["ridge_schedule"]
        assert ["R5_" + asset, drift] in contrasts["stock_corridor"]
    assert contrasts["return_ownership"] == [["P_LEG", "P00"]]
    assert contrasts["sleeve_concentration"] == [["P_SLEEVE", "P_LEG"]]
    assert CONFIG["defense"]["CASH"]["weights_pct"] == {"CNY": 100}
    assert CONFIG["defense"]["BOND"]["weights_pct"] == {"511010.SH": 100}
    assert CONFIG["defense"]["MIX"]["weights_pct"] == {"511010.SH": 50, "518880.SH": 50}
    assert set(CONFIG["sealed_diagnostics"]["common_windows"]["accounts"]) == {
        "C00", "C02", "K088", "C04", "F01", "F04"
    }
    assert CONFIG["forward"]["band_event_controls"] == {"F05": "F01", "F06": "F04", "F07": "C04"}


@pytest.mark.parametrize("phase", [0, 1])
def test_equal_per_seat_capital_and_schedule(phase):
    stock = CONFIG["stock"]
    for arm, spec in CONFIG["static_arms"].items():
        ridge, h5, reserve = initial_sleeves(CONFIG, arm, phase)
        full = arm == "R10_FULL"
        assert (sum(ridge), sum(h5), reserve) == (
            (350_000_000, 150_000_000, 0) if full else (280_000_000, 120_000_000, 100_000_000)
        )
        assert len(h5) == 5 and len(set(h5)) == 1
        schedule = stock["schedule"][spec["schedule"]]
        seats = schedule["ridge_seats_by_phase"][phase]
        assert sum(seats) == 75
        for sleeve_cash, count in zip(ridge, seats, strict=True):
            assert abs(sleeve_cash * 75 - count * sum(ridge)) < 75  # within one cent per sleeve
        first_ten = []
        for day in range(10):
            sleeve = ep50.active_sleeve_for_session(day, 0, 30, hold_sessions=schedule["ridge_hold_sessions"],
                                                   sleeves=len(seats), phase_offset=schedule["phase_start_offsets"][phase])
            first_ten.append(0 if sleeve is None else seats[sleeve])
        if spec["schedule"] == "R5":
            assert first_ten == ([15, 0] if phase == 0 else [0, 15]) * 5
        else:
            assert first_ten == ([7, 8] if phase == 0 else [8, 7]) * 5


def test_corridor_uses_equity_denominator_and_inclusive_edges():
    ridge, h5, defense = initial_sleeves(CONFIG, "R10_MIX", 1)
    cfg = CONFIG["stock"]["corridor"]
    assert cfg["denominator"] == "ridge_nav_plus_h5_nav"
    target = cfg["h5_target_pct"]
    low, high = cfg["inclusive_bounds_pct"]
    assert (low, target, high) == (25, 30, 35)
    state = CorridorTransferState(None, ridge_earmarked_cents=(0,) * 10, h5_earmarked_cents=(0,) * 5)
    assert sum(h5) / (sum(ridge) + sum(h5) + defense) == 0.24
    assert close_instruction(state, sum(ridge), sum(h5), target, high - target) == state
    for h5_cents, direction in ((100_000_000, "ridge_to_h5"), (140_000_000, "h5_to_ridge")):
        instruction = close_instruction(state, 400_000_000 - h5_cents, h5_cents, target, high - target)
        assert instruction.direction == direction and instruction.remaining_cents == 20_000_000


def test_continuous_checkpoint_precedes_first_endpoint_effect():
    dates = pd.read_parquet(ROOT / CONFIG["sources"]["parent_5m"], columns=["date"])
    dates = pd.to_datetime(dates.date).dt.strftime("%Y-%m-%d").tolist()
    assert len(dates) == CONFIG["history"]["ordinary_close_count"] + 1
    assert dates[-1] == CONFIG["history"]["terminal_open"]
    end = len(dates) - 1
    schedule = CONFIG["stock"]["schedule"]["R10"]
    args = dict(hold_sessions=schedule["ridge_hold_sessions"], sleeves=10)
    divergence = next(i for i in range(end) if ep50.active_sleeve_for_session(i, 0, end, **args)
                      != ep50.active_sleeve_for_session(i, 0, end + 10, **args))
    continuous = CONFIG["forward"]["tracks"]["continuous"]
    assert dates[divergence - 1] == continuous["latest_safe_checkpoint_close"]
    assert dates[divergence] == continuous["first_possible_divergence"]


@pytest.fixture
def empty_market():
    # The real stock step sees a synthetic, empty universe. No candidate outcomes are observed.
    days = rt.engine.parent.DAYS
    quotes = np.zeros((len(days), 0))
    market = SimpleNamespace(symbols=[], op=quotes, cl=quotes, up=quotes, down=quotes,
                             active_close=quotes, stars={}, symbol_map={}, conversions={},
                             actions={}, records=defaultdict(set))
    return market, {}, {}, {}, None


@pytest.mark.parametrize("phase", [0, 1])
@pytest.mark.parametrize("amount", [100, 1_000_003])
def test_ten_sleeve_transfer_through_real_book_step(empty_market, phase, amount):
    book = StaticStockBook(empty_market, CONFIG, "R10_BOND", phase)
    i = book.a + 10
    old_marks = (11, 12) + (0,) * 8
    book.cash[:2] -= np.array(old_marks[:2]) / 100
    book.corridor = CorridorTransferState("h5_to_ridge", amount, old_marks, (0,) * 5)
    book.step(i)
    if amount == 100:
        expected = [9 if w == 7 else 11 for w in book.ridge_seats]
    else:
        low = iter([93_334, 93_334, 93_334, 93_333, 93_333])
        expected = [next(low) if w == 7 else 106_667 for w in book.ridge_seats]
    assert book.log["corridor_tranches"] == [(i, 10, "h5_to_ridge", amount, tuple(expected))]
    assert book.log["transfers"] == [(i, 0, "released", 11), (i, 10, "withheld", amount)]
    expected[1] += 12  # The inactive sleeve retains its old earmark; the active one released only the old 11.
    assert book.corridor.ridge_earmarked_cents == tuple(expected)
    assert book.log["daily"][-1][2] == pytest.approx(4_000_000)


@pytest.mark.parametrize("direction", ["ridge_to_h5", "h5_to_ridge"])
def test_five_sleeve_transition_matches_native(direction):
    state = CorridorTransferState(direction, 106, (1, 2, 3, 4, 5), (6, 7, 8, 9, 10))
    for free in (0, 101, 300):
        assert weighted_corridor_tranche(state, free, [15] * 5, [1] * 5) == withhold_and_split_tranche(state, free)


def test_corridor_reserves_cash_and_waits_for_natural_expiry(empty_market):
    book = StaticStockBook(empty_market, CONFIG, "R10_MIX", 0)
    book.corridor = CorridorTransferState("ridge_to_h5", 106, (0,) * 10, (0,) * 5)
    reserved = np.zeros(15, dtype=int)
    reserved[0] = 25
    book.cash[0] = 1.25
    book.i = book.a
    book.transfers({0: (10, 7)}, reserved)
    assert book.corridor.remaining_cents == 106
    book.i += 10
    book.transfers({0: (10, 7)}, reserved)
    assert book.corridor.remaining_cents == 6
    assert book.corridor.h5_earmarked_cents == (20,) * 5
    assert book.cash[0] == 0.25


@pytest.mark.parametrize("rule", [BY_LEG, BY_SLEEVE])
def test_overlapping_refunds_keep_request_identity(rule):
    initial = {"ridge": [7] * 5, "h5": [3] * 5}
    start = ParkingState("historical/test/p0", (75, 25))
    first = parking_open(start, 7, -40, {"h5": 0}, {"h5": 0}, initial, rule)
    second = parking_open(first.state, 8, -20, {"ridge": 0, "h5": 1}, {"ridge": 0, "h5": 0}, initial, rule)
    assert second.state.outstanding == (30, 10)
    assert [(p.claim.request_id, p.claim.cents, p.waiting_sessions) for p in second.paid if p.claim.leg == "ridge"] == [
        (first.request_id, 30 if rule == BY_LEG else 6, 1),
        (second.request_id, 15 if rule == BY_LEG else 3, 0),
    ]
    initial_amount = sum(start.outstanding)
    paid_cents = sum(p.claim.cents for p in (*first.paid, *second.paid))
    assert initial_amount == second.state.unassigned + paid_cents + sum(c.cents for c in second.state.unpaid)
    if rule == BY_SLEEVE:
        waiting = [(c.request_id, age) for c, age in second.state.pending_at(10) if c.leg == "ridge" and c.sleeve == 2]
        assert waiting == [(first.request_id, 3), (second.request_id, 2)]
    assert first.state.last_session == 7
    with pytest.raises(ValueError, match="one ordinary transition"):
        parking_open(second.state, 8, 0, {}, {}, initial, rule)


def test_sign_reversal_releases_before_deposit_and_keeps_both_flows():
    principal = {"ridge": [7] * 5, "h5": [3] * 5}
    state = ParkingState("test", (70, 30))
    refund = parking_open(state, 1, -75, {"h5": 0}, {"h5": 0}, principal, BY_LEG)
    assert refund.available == {"h5": 22}
    assert refund.state.outstanding == (17, 8)
    positive = parking_open(refund.state, 2, 100, {"ridge": 0, "h5": 1},
                            {"ridge": 4, "h5": 10}, principal, BY_LEG)
    assert [(p.claim.request_id, p.claim.cents) for p in positive.paid] == [(refund.request_id, 53)]
    assert positive.deposited == {"ridge": 57, "h5": 10}
    assert positive.request_id != refund.request_id
    assert positive.available == {"ridge": 0, "h5": 0}
    assert positive.state.outstanding == (74, 18) and positive.state.unpaid == ()


def test_zero_request_still_releases_and_excess_request_is_capped():
    principal = {"ridge": [4, 3, 1, 1, 1], "h5": [3] * 5}
    first = parking_open(ParkingState("test", (10, 0)), 1, -50, {}, {}, principal, BY_SLEEVE)
    assert [c.cents for c in first.assigned] == principal["ridge"]
    assert first.state.unassigned == 0
    second = parking_open(first.state, 2, 0, {"ridge": 0}, {"ridge": 1}, principal, BY_SLEEVE)
    assert second.available == {"ridge": 5}
    assert sum(c.cents for c in second.state.unpaid) == 6
    assert not second.assigned and not second.deposited


@pytest.mark.parametrize("arm", ["P_LEG", "P_SLEEVE"])
def test_cash_return_real_stock_step_and_terminal_cutoff(empty_market, arm):
    dates = rt.engine.parent.DAYS
    vol = pd.Series(dtype=float)
    book = CashReturnBook(empty_market, CONFIG, arm, 0, vol)
    for k, sigma in enumerate([0.26, 0.13]):
        vol.loc[dates[book.a + k - 1]] = sigma
        book.step(book.a + k)
        assert book.log["daily"][-1][2] == pytest.approx(5_000_000)
    assert [x[-1] for x in book.log["parking_requests"]] == [250_000_000, -100_000_000]
    assert book.parking.unassigned == 0 and book.parking.unpaid
    snapshot = book.parking
    book.step(book.b)  # The fixture has no terminal volatility value.
    assert book.parking == snapshot and len(book.log["parking_requests"]) == 2
    assert book.log["parking_censored"] == list(snapshot.pending_at(book.b))
    assert book.log["daily"][-1][2] == pytest.approx(5_000_000)
    with pytest.raises(ValueError, match="new valuation"):
        book.step(book.b)


def test_incomplete_stock_step_does_not_commit_parking_events(empty_market, monkeypatch):
    days = rt.engine.parent.DAYS
    book = CashReturnBook(empty_market, CONFIG, "P_LEG", 0, pd.Series(.26, index=days))
    previous = book.parking

    def fail_settlement(book, i):
        raise ValueError("missing valuation")

    monkeypatch.setattr(rt.engine.Book, "step", fail_settlement)
    with pytest.raises(ValueError, match="missing valuation"):
        book.step(book.a)
    assert book.parking == previous and not book.log["parking_requests"] and not book.log["parking_deposits"]
    with pytest.raises(RuntimeError, match="Discard"):
        book.step(book.a)

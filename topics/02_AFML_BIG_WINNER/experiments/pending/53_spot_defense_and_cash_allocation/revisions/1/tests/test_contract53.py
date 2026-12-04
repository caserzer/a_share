"""Preregistration fixtures use synthetic money or sealed calendars, never EP53 returns."""

from importlib import import_module
from pathlib import Path
import sys

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((ROOT / "config.yaml").read_text())
sys.path.insert(0, str(ROOT / "code"))
sys.path.insert(0, str((ROOT / CONFIG["sources"]["ep51_band"]).parent))

from contract53 import allocate_cents, assign_return, ep50, initial_sleeves, release_returns
from band51 import CorridorTransferState, close_instruction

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
        assert allocate_cents(75, seats) == seats  # Also applies to incoming C01 tranches.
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


@pytest.mark.parametrize("arm", ["P_LEG", "P_SLEEVE"])
def test_refund_ownership_waits_and_pays_once(arm):
    rule = CONFIG["parking"]["arms"][arm]
    principal = {"ridge": [7] * 5, "h5": [3] * 5}
    remaining, claims = assign_return(75, {"ridge": 70, "h5": 30}, principal, rule)
    # Exact 52.5/22.5 ties break to Ridge. A return assigned today cannot be assigned again.
    assert remaining == {"ridge": 17, "h5": 8}
    assert sum(claims.values()) == 75
    with pytest.raises(ValueError, match="exceeds"):
        assign_return(26, remaining, principal, rule)
    unpaid, paid = release_returns(claims, {"h5": 0})
    expected_day_one = 22 if arm == "P_LEG" else 5
    assert paid == {("h5", 0): expected_day_one}
    assert sum(unpaid.values()) + expected_day_one == 75
    totals = {"ridge": 0, "h5": expected_day_one}
    for sleeve in range(5):
        unpaid, paid = release_returns(unpaid, {"ridge": sleeve, "h5": sleeve})
        for (leg, _), cents in paid.items():
            totals[leg] += cents
    assert unpaid == {}
    assert totals == {"ridge": 53, "h5": 22}
    assert sum(totals.values()) + sum(remaining.values()) == 100
    assert release_returns(unpaid, {"ridge": 0, "h5": 0}) == ({}, {})


def test_refund_respects_original_weights_and_zero_unreturned_contribution():
    rule = CONFIG["parking"]["arms"]["P_SLEEVE"]
    # Unequal toy sleeves expose a mistaken equal split that the default five equal sleeves would hide.
    principal = {"ridge": [4, 3, 1, 1, 1], "h5": [3] * 5}
    debt, claims = assign_return(10, {"ridge": 10, "h5": 0}, principal, rule)
    assert debt == {"ridge": 0, "h5": 0}
    assert claims == {("ridge", i): amount for i, amount in enumerate(principal["ridge"])}
    assert assign_return(0, debt, principal, rule) == (debt, {})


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

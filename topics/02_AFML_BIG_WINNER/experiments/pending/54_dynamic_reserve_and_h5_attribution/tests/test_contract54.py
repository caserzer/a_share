"""Synthetic registration checks. These tests never run a historical strategy."""

from copy import deepcopy
from collections import defaultdict
from math import sqrt
from pathlib import Path
from statistics import stdev
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
from contract54 import donor_capacity, ep53, equity_target, internal_tranche, reserve_day
from books54 import PrimaryBook
from gates54 import CELLS, Rotation, signal_gate
from verify_registration import validate

CONFIG = yaml.safe_load((ROOT / "config.yaml").read_text())
SEATS = {"ridge": (15,) * 5, "h5": (6,) * 5}


def rules(ridge="whole", h5="whole"):
    return {"ridge": ridge, "h5": h5}


@pytest.mark.parametrize("policy,parent", [("whole", ep53.BY_LEG), ("split", ep53.BY_SLEEVE)])
def test_original_corners_exact_across_requests(policy, parent):
    a = b = ep53.ParkingState("synthetic")
    for day, request in enumerate([101, -75, 180, -125, -200, 0, 50, 0, -50, 55, 0, 0]):
        active = {"h5": day % 5}
        if day % 2 == 0:
            active["ridge"] = (day // 2) % 5
        cash = {leg: 72 for leg in active}
        x = ep53.parking_open(a, day, request, active, cash, SEATS, parent)
        y = reserve_day(b, day, request, active, cash, SEATS, rules(policy, policy))
        assert y == x
        a, b = x.state, y.state


@pytest.mark.parametrize("ridge,h5,expected", [("whole", "split", (70, 6)), ("split", "whole", (14, 30))])
def test_crossed_refund_rules(ridge, h5, expected):
    state = ep53.ParkingState("x", (70, 30))
    active = {"ridge": 0, "h5": 0}
    d = reserve_day(state, 12, -100, active, dict.fromkeys(active, 0), SEATS, rules(ridge, h5))
    assert tuple(d.available[k] for k in active) == expected
    assert sum(d.available.values()) + sum(c.cents for c in d.state.unpaid) == 100
    assert d.state.outstanding == (0, 0)


def test_three_day_lock_and_first_subsequent_leg_rotation():
    state = ep53.ParkingState("delay", (70, 30))
    paid = []
    for i in range(5):
        active = {"h5": i}
        if i % 2 == 0:
            active["ridge"] = i // 2
        day = reserve_day(state, i, -100 if i == 0 else 0, active, dict.fromkeys(active, 0),
                          SEATS, rules("delayed", "delayed"))
        paid.extend(day.paid)
        state = day.state
    assert [(p.claim.leg, p.waiting_sessions, p.paid_sleeve, p.claim.cents) for p in paid] == [
        ("h5", 3, 3, 30), ("ridge", 4, 2, 70)]
    assert not state.unpaid


def test_cap_shared_capacity_oldest_first_and_terminal_censoring():
    claim = ep53.ReturnClaim("prev", 0, "h5", None, 40)
    state = ep53.ParkingState("cap", (0, 30), (claim,), 0)
    # Leg basis is 500 + 40 old + 30 new = 570. Cap = floor(1.25 * 570 / 5) = 142.
    marks = {"h5": [100] * 5}
    d = reserve_day(state, 1, -30, {"h5": 0}, {"h5": 0}, SEATS, rules("capped", "capped"), prior_equity=marks)
    assert [(p.claim.request_id, p.claim.cents) for p in d.paid] == [("prev", 40), ("cap/1", 2)]
    rest = d.state.unpaid[0]
    assert (rest.request_id, rest.assigned_session, rest.cents) == ("cap/1", 1, 28)
    assert d.state.pending_at(3) == ((rest, 2),)
    next_day = reserve_day(d.state, 2, 25, {"h5": 1}, {"h5": 0}, SEATS, rules("capped", "capped"),
                           prior_equity={"h5": [142, 100, 100, 100, 100]})
    assert (next_day.paid[0].claim.cents, next_day.deposited, next_day.available) == (28, {"h5": 25}, {"h5": 3})


def test_r10_seat_weighted_cap_and_saturated_recipient():
    seats = {"ridge": (7, 8) * 5, "h5": (6,) * 5}
    state = ep53.ParkingState("r10", (150, 0))
    marks = {"ridge": [150] + [0] * 9}
    capped = rules("capped", "whole")
    full = reserve_day(state, 0, -150, {"ridge": 0}, {"ridge": 0}, seats, capped, prior_equity=marks)
    assert not full.paid and full.state.unpaid[0].cents == 150
    next_day = reserve_day(full.state, 1, 0, {"ridge": 1}, {"ridge": 0}, seats, capped, prior_equity=marks)
    assert next_day.paid[0].claim.cents == 40  # 1.25 * 300 * 8 / 75


def test_invalid_cash_snapshot_and_repeated_session():
    state = ep53.ParkingState("invalid")
    with pytest.raises(ValueError):
        reserve_day(state, 1, 0, {"h5": 0}, {"h5": -1}, SEATS, rules())
    with pytest.raises(ValueError):
        reserve_day(state, 1, 0, {"h5": 0}, {"h5": 10}, SEATS, rules(h5="capped"))
    with pytest.raises(ValueError):
        reserve_day(ep53.ParkingState("old", last_session=1), 1, 0, {}, {}, SEATS, rules())


class SyntheticStock:
    a, b, rs = 0, 3, 5

    def __init__(self):
        self.cash = [700000.0] * 5 + [300000.0] * 5
        self.log = defaultdict(list)

    def rotations(self, i):
        return {i: None, 5 + i: None}

    def step(self, i):
        self.log["daily"].append((i, str(i), sum(self.cash), sum(self.cash)))
        self.log["sleeves"].extend((i, p, amount, 0, 0, 0) for p, amount in enumerate(self.cash))


@pytest.mark.parametrize("arm", ["H5_SPLIT", "RIDGE_SPLIT", "DELAY3", "CAP125", "P_LEG", "P_SLEEVE"])
def test_primary_adapter_with_synthetic_stock_only(arm):
    stock = SyntheticStock()
    book = PrimaryBook(stock, CONFIG, arm, 0, [0.98, 1, 1].__getitem__)
    for i in range(4):
        book.step(i)
        assert book.log["daily"][-1][2] == pytest.approx(5000000)
        outside = sum(book.log["parking_balances"][-1][1:]) / 100
        assert stock.log["daily"][-1][2] + outside == pytest.approx(5000000)
    assert len(book.log["parking_requests"]) == 3
    assert all(claim.request_id.startswith(f"historical/{arm}/p0/") for claim, age in book.log["parking_censored"])
    if arm == "DELAY3":
        assert sum(c.cents for c, _ in book.log["parking_censored"]) == 10000000
    with pytest.raises(ValueError):
        book.step(3)


def test_signals_cutoffs_and_semideviation_denominator():
    r = [0.03, -0.04] * 10 + [0.07] * 10
    assert equity_target(r, "lag10") == pytest.approx(0.13 / (stdev(r[:20]) * sqrt(252)))
    assert equity_target(r[:20], "semi20") == pytest.approx((0.13 / sqrt(2)) / sqrt(252 * (10 * 0.04 ** 2 / 20)))
    assert equity_target(r[:20], "sym20") != equity_target(r, "sym20")
    assert equity_target(r[:29], "lag10") == equity_target([0] * 20, "sym20") == 1
    assert equity_target([None] + [0.1] * 19, "semi20") == equity_target([0.1] * 20, "semi20") == 1


def test_donor_and_internal_transfers_boundaries():
    assert donor_capacity(333, 1000, 1, 3, 100) == 0
    assert donor_capacity(350, 1000, 1, 3, 100) == 16
    assert donor_capacity(350, 1000, 1, 3, 4) == 4
    seats = (1,) * 5
    assert internal_tranche((150, 50, 100, 100, 100), seats, 0, 100) == (0,) * 5
    assert internal_tranche((190, 60, 90, 80, 80), seats, 0, 90) == (0,) * 5
    assert internal_tranche((200, 40, 10, 140, 110), seats, 0, 55) == (0, 22, 33, 0, 0)
    assert internal_tranche((200, 40, 10, 140, 110), seats, 0, 0) == (0,) * 5
    assert internal_tranche((210, 40, 10, 90, 100), seats, 0, 55, leg_only_claims=50) == (0, 22, 33, 0, 0)


def event_rows():
    rotations = (Rotation(1, 0.02, 0.8, 1, 0.01), Rotation(2, 0.02, 0.8, 0.9, -0.05),
                 Rotation(3, -0.04, 1, 0.9, -0.01), Rotation(4, -0.03, 0.8, 0.9, -0.02))
    return {key: dict(inputs_complete=True, sym_events=4, sym_material_events=4, lag_material_events=3,
                      sym_material_median_mdd=0.08, lag_material_median_mdd=0.04,
                      sym_mean_return=-0.02 if key[2] == "ridge" else 0.01, rotations=rotations)
            for key in CELLS}


@pytest.mark.parametrize("name", ["timing", "downside", "asymmetric"])
def test_d3_requires_evidence_in_both_segments_and_phases(name):
    rows = event_rows()
    gate = CONFIG["gate_policy"]
    assert signal_gate(name, rows, gate) == "ELIGIBLE"
    r = rows[1, 2, "ridge"]
    if name == "downside":
        r["rotations"] = r["rotations"][:3]
    elif name == "timing":
        r["sym_material_events"] = 1
    else:
        r["sym_events"] = 1
    assert signal_gate(name, rows, gate) == "INSUFFICIENT_EVENTS"
    r["inputs_complete"] = False
    assert signal_gate(name, rows, gate) == "BLOCKED_DATA"


def test_signal_comparisons_and_zero_denominator():
    rows = event_rows()
    gate = CONFIG["gate_policy"]
    for leg in ("ridge", "h5"):
        rotations = rows[0, 1, leg]["rotations"]
        rows[0, 1, leg].update(lag_material_median_mdd=0.14, sym_mean_return=0,
                               rotations=(Rotation(1, 0.02, 0.8, 0.9, 0.01), *rotations[1:]))
    for name in ("timing", "downside", "asymmetric"):
        assert signal_gate(name, rows, gate) == "GATE_NOT_MET"
    rows[0, 1, "h5"]["rotations"] = ()
    assert signal_gate("downside", rows, gate) == "INSUFFICIENT_EVENTS"


def test_registry_counts_and_rejects_confounds():
    assert validate(CONFIG) == {"primary": 8, "conditional_max": 32, "historical_max": 40}
    bad = deepcopy(CONFIG)
    bad["primary"]["H5_SPLIT"]["changes"]["schedule"] = "R10"
    with pytest.raises(ValueError):
        validate(bad)
    bad = deepcopy(CONFIG)
    bad["conditional"]["TEN_DONOR"]["requires"] = ["TEN_DONOR"]
    with pytest.raises(ValueError, match="dependency"):
        validate(bad)
    bad = deepcopy(CONFIG)
    bad["conditional"]["POSTSALE"]["control"] = "P_LEG"
    with pytest.raises(ValueError, match="P00"):
        validate(bad)

"""Revision 2 pre-execution tests, using synthetic signals, cash, quotes and ranks."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
import verify_registration as verifier
from books54 import PrimaryBook, stock_for_arm
from checks54 import september_rank_parity, ten_reference_pairs
from contract54 import ep53, equity_target, internal_from_journals
from fund54 import FundDividends, mark_free_pool
from gates54 import (CELLS, FundingDay, Rotation, align_events, downside_states, material_tightenings,
                     sale_cash_evidence, sale_cash_gate, signal_gate)
from ten54 import TenSleeveStock, band, rt

CFG = yaml.safe_load((ROOT / "config.yaml").read_text())


def test_downside_credits_early_and_persistent_protection_on_one_common_denominator():
    sym = equity_target([-0.006] * 20, "sym20")
    semi = equity_target([-0.006] * 20, "semi20")
    assert sym == 1 and 0 < semi < 1
    rotations = [Rotation(8, -0.06, sym, semi, -0.02), Rotation(10, -0.07, 0.9, semi, 0.03),
                 Rotation(12, 0.02, 0.8, 1, -0.01), Rotation(14, 0.02, 0.8, 0.9, 0.01),
                 Rotation(16, 0, 1, semi, 0), Rotation(18, -0.01, 1, 1, -0.03)]
    rows = {k: dict(inputs_complete=True, rotations=rotations) for k in CELLS}
    assert signal_gate("downside", rows, CFG["gate_policy"]) == "ELIGIBLE"
    down = downside_states(rotations)["down"]
    assert (down["days"], down["sym"], down["semi"], down["semi_positive"], down["semi_negative"]) == (2, 1, 2, 1, 1)
    assert down["semi_amount"] / down["days"] == pytest.approx(1 - semi)
    assert downside_states(rotations)["flat"]["days"] == 1
    with pytest.raises(ValueError, match="Duplicate"):
        downside_states([*rotations, rotations[0]])


def test_material_tightening_detects_ten_points_inside_protection_and_deduplicates():
    assert material_tightenings([0.87] * 6 + [0.46, 0.45, 0.44]) == [6]
    assert material_tightenings([0.87] * 6 + [0.85, 0.83, 0.81, 0.79, 0.77, 0.75]) == [10]
    assert material_tightenings([1] * 6 + [0.98] * 5) == []
    assert material_tightenings([0.9] * 6 + [0.8, 0.7, 0.68, None] + [0.75] * 6 + [0.65]) == [6, 16]
    assert material_tightenings([None] + [0.9] * 5 + [0.7]) == []


def test_events_use_first_scheduled_rotation_within_segment_and_report_missing_or_duplicate():
    audit = align_events([4, 5, 6, 8, 14, 21], [6, 10, 16, 22], {6, 16, 22}, segment=(5, 19), horizon=5)
    assert audit == [(5, 6, "eligible"), (6, 6, "same_rotation"), (8, 10, "missing_basket"),
                     (14, 16, "outside_window")]


def test_timing_phase_averages_segments_without_pooling_or_a_single_cell_veto():
    rows = {k: dict(inputs_complete=True, sym_material_events=2, lag_material_events=2,
                    sym_material_median_mdd=0.06, lag_material_median_mdd=0.02) for k in CELLS}
    for leg in ("ridge", "h5"):
        rows[0, 2, leg]["sym_material_median_mdd"] = 0.01
    assert signal_gate("timing", rows, CFG["gate_policy"]) == "ELIGIBLE"
    for leg in ("ridge", "h5"):
        rows[0, 1, leg]["sym_material_median_mdd"] = 0.02
    assert signal_gate("timing", rows, CFG["gate_policy"]) == "GATE_NOT_MET"
    rows[0, 1, "h5"]["lag_material_events"] = 1
    assert signal_gate("timing", rows, CFG["gate_policy"]) == "INSUFFICIENT_EVENTS"


def funding_days():
    return [FundingDay(i, 10 if i in (0, 1, 2, 4, 6, 7) else 0, 2 if i in (0, 1, 2, 4, 6, 7) else 0,
                       (9, 4), (2, 9), -0.01 if i else 0.01) for i in range(9)]


def test_postsale_uses_only_d4_two_fundable_nonoverlapping_episodes_in_each_phase():
    docs = funding_days()
    assert sale_cash_evidence(docs) == (3, [(0, 1, 6), (6, 6, 6)])
    assert sale_cash_gate({0: docs, 1: docs}) == "ELIGIBLE"
    assert sale_cash_gate({0: docs, 1: []}) == "INSUFFICIENT_EVENTS"
    assert sale_cash_gate({0: docs, 1: None}) == "BLOCKED_DATA"
    assert sale_cash_gate({0: docs, 1: [replace(d, index_return5=0) for d in docs]}) == "GATE_NOT_MET"
    assert sale_cash_gate({0: docs, 1: [replace(d, free_cash=(0, 0)) for d in docs]}) == "GATE_NOT_MET"
    assert sale_cash_gate({0: docs, 1: [replace(d, index_return5=None) for d in docs]}) == "INSUFFICIENT_EVENTS"
    immature = [FundingDay(i, 10, 0, (5,), (5,), -0.1 if i == 5 else 0.1) for i in range(6)]
    assert sale_cash_evidence(immature) == (1, [])


@pytest.mark.parametrize("rs", [5, 10])
def test_internal_room_consumed_by_same_donor_only_and_does_not_debit_cash_twice(rs):
    def debit(free):
        return internal_from_journals(
            (200, 40, 10, 140, 110), (1,) * 5, 0, free, 0, session=18, leg="h5", ridge_sleeves=rs,
            parking_deposits=[(18, "a", "h5", 0, 40), (18, "a", "ridge", 0, 70), (17, "c", "h5", 0, 60)],
            stock_transfers=[(18, rs, "withheld", 25), (18, rs, "released", 80), (18, 0, "withheld", 23)])
    assert debit(500) == (0, 14, 21, 0, 0)
    assert debit(10) == (0, 4, 6, 0, 0)
    assert not any(debit(0))


def test_fund_liquidation_dividend_stays_with_record_owners_through_payment():
    journal = FundDividends()
    journal.record("bond/ex1", 100, (1, 3), (9, 1))
    assert journal.accrue("bond/ex1", "0.0011") == (3, 8)
    ex, _ = mark_free_pool(11, (0, 0), (9, 1), receivables=journal.outstanding())
    assert ex == (3, 8)
    with pytest.raises(ValueError):
        journal.accrue("bond/ex1", "0.0011")
    paid = journal.pay("bond/ex1")
    # New Ridge cash cannot acquire H5's ex-date receivable, even on the payment day.
    assert mark_free_pool(111, (100, 0), (109, 1), receivables=journal.outstanding(),
                          cash_from_dividends=paid)[0] == (103, 8)
    assert journal.outstanding() == (0, 0)
    with pytest.raises(ValueError):
        journal.pay("bond/ex1")
    journal.record("bond/ex2", 0, (0, 0), (0, 0))
    assert journal.accrue("bond/ex2", "0.02") == (0, 0)


def test_fund_unit_tail_and_two_fallbacks_are_reconciled_separately_to_the_cent():
    balances, bases = mark_free_pool(15, (0, 0), (1, 3), residual_unit_nav=11, residual_unit_owners=(2, 0))
    assert balances == (12, 3) and bases == {"common": "gross_contributions", "residual": "identified_units"}
    assert mark_free_pool(1, (0, 0), (1, 1))[0] == (1, 0)
    assert mark_free_pool(10, (0, 0), (0, 0)) == ((7, 3), {"common": "initial_70_30", "residual": "empty"})
    with pytest.raises(ValueError, match="exceed"):
        mark_free_pool(1, (0, 0), (0, 0), receivables=(1, 1))


def synthetic_ctx():
    quotes = np.ones((len(rt.engine.parent.DAYS), 1))
    market = SimpleNamespace(symbols=np.array(["sample"]), symbol_map={0: "sample"}, stars={0: False},
                             cl=quotes, op=quotes, up=quotes * 1.1, down=quotes * 0.9,
                             active_close=quotes.astype(bool), conversions={}, actions={}, records=defaultdict(list))
    return (market, {}, {}, {}, None)


@pytest.mark.parametrize("phase", [0, 1])
def test_ten_stock_native_step_decides_on_both_types_of_unpaid_once(phase, monkeypatch):
    stock = TenSleeveStock(synthetic_ctx(), CFG, phase, corridor=True)
    assert stock.policy == "drift" and list(stock.ridge_seats) == CFG["history"]["ridge_r10"][f"seats_p{phase}"]
    stock.cash[:10], stock.cash[10:] = 7, 6
    unpaid = (ep53.ReturnClaim("leg", 0, "h5", None, 400), ep53.ReturnClaim("sleeve", 0, "h5", 1, 600))
    state = ep53.ParkingState("synthetic", (100000, 0), unpaid)
    calls = []
    original = band.close_instruction

    def capture(state, ridge, h5, target, width):
        calls.append((ridge, h5))
        return original(state, ridge, h5, target, width)

    monkeypatch.setattr(band, "close_instruction", capture)
    stock.step(stock.a, parking=state)
    assert calls == [(7000, 4000)]
    close = stock.log["corridor"][-1]
    assert close[4:8] == (True, True, "h5_to_ridge", 700)
    stock.step(stock.b, parking=state)
    assert stock.log["corridor"][-1][4:6] == (False, False) and len(calls) == 1


@pytest.mark.parametrize("phase", [0, 1])
def test_ten_expiry_releases_existing_earmark_and_allocates_in_seat_proportions(phase):
    stock = TenSleeveStock(synthetic_ctx(), CFG, phase, corridor=True, donor_screen=True)
    assert tuple(round(v * 100) for v in stock.cash[:10]) == tuple(ep53.allocate_cents(350000000, stock.ridge_seats))
    stock.i = stock.a + 10
    stock.corridor = replace(stock.corridor, direction="h5_to_ridge", remaining_cents=100,
                             ridge_earmarked_cents=(10,) + (0,) * 9)
    reserved = np.zeros(15, dtype=int)
    stock.remaining_donor_room = [75] * 15
    old = stock.cash.copy()
    stock.transfers({0: (10, stock.ridge_seats[0]), 10: (5, 6)}, reserved)
    assert stock.corridor.ridge_earmarked_cents == stock.ridge_seats
    assert stock.corridor.remaining_cents == 25 and stock.cash[10] == pytest.approx(old[10] - 0.75)
    assert stock.cash[0] == pytest.approx(old[0] + 0.1)


@pytest.mark.parametrize("arm", ["TEN_DRIFT", "TEN_CORRIDOR", "TEN_CAP"])
def test_outer_cash_account_runs_its_native_ten_schedule_on_synthetic_settlement(arm):
    stock = stock_for_arm(synthetic_ctx(), CFG, arm, 0)
    book = PrimaryBook(stock, CFG, arm, 0, lambda i: 0.7 if i == stock.a else 1)
    for i in range(stock.a, stock.a + 3):
        book.step(i)
        assert book.log["daily"][-1][2] == pytest.approx(5000000)
    assert len(book.prior_equity["ridge"]) == 10 and len(stock.log["corridor"]) == 3
    assert bool(book.state.unpaid) == (arm == "TEN_CAP")


def test_every_registered_ten_arm_uses_external_corridor_on_its_stock_side():
    ctx = synthetic_ctx()
    for arm in (k for k in CFG["conditional"] if k.startswith("TEN_")):
        stock = stock_for_arm(ctx, CFG, arm, 1)
        assert stock.rs == 10 and stock.policy == "drift"
        assert stock.outer_corridor == (arm != "TEN_DRIFT")
        assert stock.donor_screen == (arm == "TEN_DONOR")


def test_ten_comparisons_preserve_phases_and_only_include_executed_accounts():
    pairs = ten_reference_pairs(CFG, ((a, p) for a in ("TEN_DRIFT", "TEN_BOND", "CAP125") for p in (0, 1)))
    assert len(set(pairs)) == 12 and ("TEN_BOND", "R10_MIX", 1) in pairs
    assert ten_reference_pairs(CFG, []) == []
    with pytest.raises(ValueError, match="both"):
        ten_reference_pairs(CFG, [("TEN_BOND", 0)])
    full = ten_reference_pairs(CFG, [(k, p) for k in CFG["conditional"] for p in (0, 1)])
    assert len(set(full)) == 60


def test_september_parity_rejects_missing_extra_rank_and_eligibility_differences():
    frame = pd.DataFrame([("2026-09-01", "a", 1, 1, 2, True, False), ("2026-09-01", "b", 1, 2, 1, False, True),
                          ("2026-09-30", "a", 2, 1, 1, True, True), ("2026-10-09", "a", 3, 1, 1, True, True)],
                         columns=["signal_date", "instrument", "entry_idx", "r", "q", "ami_ok", "adv_ok"])
    assert september_rank_parity(frame, frame.iloc[::-1], CFG)[0] == "PASS"
    changed = frame.copy()
    changed.loc[0, ["r", "ami_ok"]] = [2, False]
    changed.loc[2, "instrument"] = "c"
    status, audit, differences = september_rank_parity(frame, changed, CFG)
    assert status == "BLOCKED_DATA" and audit == dict(sealed_rows=3, missing_keys=1, extra_keys=1,
        r_differences=1, q_differences=0, ami_ok_differences=1, adv_ok_differences=0)
    assert set(differences["difference"]) == {"missing_key", "extra_key", "r", "ami_ok"}
    assert september_rank_parity(frame, frame.iloc[:0], CFG)[0] == "BLOCKED_DATA"


def test_registry_rejects_hidden_timing_dependency_and_missing_combo_account():
    for key, change in [("POSTSALE", {"requires": ["LAG10"]}), ("TEN_CAP_BOND", {"requires": []})]:
        cfg = deepcopy(CFG)
        cfg["conditional"][key].update(change)
        with pytest.raises(ValueError):
            verifier.validate(cfg)


def test_revision_promotion_is_one_time_and_refuses_existing_execution(tmp_path, monkeypatch):
    seal = tmp_path / "registration.sha256"
    seal.write_bytes((ROOT / "revisions/1/registration.sha256").read_bytes())
    monkeypatch.setattr(verifier, "ROOT", tmp_path)
    monkeypatch.setattr(verifier, "SEAL", seal)
    (tmp_path / "execution_r1").mkdir()
    with pytest.raises(ValueError):
        verifier.issue_revision("new")
    assert verifier.digest(seal) == verifier.V1_SHA
    (tmp_path / "execution_r1").rmdir()
    verifier.issue_revision("new")
    with pytest.raises(ValueError):
        verifier.issue_revision("replacement")
    assert seal.read_text() == "new"

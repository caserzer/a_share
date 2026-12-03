from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from band51 import (  # noqa: E402
    CorridorTransferState,
    GridArm,
    adaptive_width,
    buy_headroom_cents,
    close_instruction,
    diagnostic_arms,
    evaluate_corridor_close,
    frequency_matched_width,
    grid,
    h5_bounds,
    weekly_reference,
)


def reference(days=160):
    idx = pd.bdate_range("2021-01-04", periods=days)
    daily = np.tile([0.01, -0.02, 0.04, -0.01], (days + 3) // 4)[:days]
    return pd.DataFrame(
        {
            "i": np.arange(days),
            "ridge_nav": 100.0,
            "h5_nav": 100.0 * np.cumprod(1 + daily),
            "net_to_ridge": 0,
        },
        index=idx,
    )


def test_full_matrix_and_only_registered_aliases():
    arms = list(grid())
    cells = {(t, w) for t in range(51) for w in range(51)}
    assert len(set(arms)) == 10506
    assert len({a.canonical() for a in arms}) == 10202
    for ph in (0, 1):
        for policy in ("fixed", "adaptive"):
            assert {
                (a.target_pct, a.base_width_pp)
                for a in arms
                if a.phase == ph and a.policy == policy
            } == cells
        assert GridArm(ph, 0, "adaptive", 50).canonical() == GridArm(
            ph, 0, "drift", None
        )
        assert GridArm(ph, 2, "adaptive", 0).canonical() == GridArm(ph, 2, "fixed", 0)
        assert GridArm(ph, 50, "fixed", 50).canonical() != GridArm(
            ph, 50, "drift", None
        )


def test_diagnostic_coverage_and_cash_sibling():
    paths = list(diagnostic_arms())
    d1, d2 = ({arm for label, arm in paths if label == group} for group in ("D1", "D2"))
    assert (len(d1), len(d2), len(d1 | d2), len(d1 & d2)) == (12, 12, 20, 4)
    assert all(arm.phase == 0 for arm in d1 if arm.ridge_sleeves == 10)
    assert {arm.budget for arm in d2} == {"R500", "R350_cash150", "R350_H150"}


def test_target_ceiling_and_width_boundaries():
    assert h5_bounds(30, 5) == (25, 35)
    assert h5_bounds(45, 10) == (35, 55)
    assert h5_bounds(2, 10) == (0, 12)
    assert h5_bounds(50, 50) == (0, 100)
    s = CorridorTransferState()
    assert close_instruction(s, 4800, 5200, 45, 10) == s
    assert close_instruction(s, 4500, 5500, 45, 10).direction == "h5_to_ridge"
    assert close_instruction(s, 6500, 3500, 45, 10).direction == "ridge_to_h5"
    assert close_instruction(s, 7000, 3000, 30, 0) == s
    assert close_instruction(s, 7001, 2999, 30, 0).remaining_cents == 1
    assert close_instruction(s, 10000, 0, 0, 0) == s
    with pytest.raises(ValueError):
        close_instruction(s, 9999, 1, 0, 50)


@pytest.mark.parametrize(
    "target,width",
    [(51, 0), (1.5, 0), (False, 5), (30, -1), (30, float("nan")), (30, 51)],
)
def test_invalid_band_rejected(target, width):
    with pytest.raises(ValueError):
        h5_bounds(target, width)


@pytest.mark.parametrize("ridge", [0, 6499, 6500, 6501, 7000, 7499, 7500, 7501, 10000])
def test_30_5_matches_parent_operator(ridge):
    s = CorridorTransferState()
    assert close_instruction(s, ridge, 10000 - ridge, 30, 5) == evaluate_corridor_close(
        s, ridge, 10000 - ridge
    )


def test_pending_instruction_after_weekly_widening_and_center_crossing():
    s = CorridorTransferState(
        ridge_earmarked_cents=(0,) * 5, h5_earmarked_cents=(11, 0, 0, 0, 0)
    )
    order = close_instruction(s, 7600, 2400, 30, 5)
    assert order.remaining_cents == 600 and order.direction == "ridge_to_h5"
    assert close_instruction(order, 7350, 2650, 30, 20) == order
    cancelled = close_instruction(order, 6900, 3100, 30, 20)
    assert cancelled.direction is None and cancelled.remaining_cents == 0
    assert cancelled.h5_earmarked_cents == s.h5_earmarked_cents


def test_week_uses_only_prior_20_and_120_returns_and_survives_holiday():
    f = reference()
    # Simulate an exchange holiday on Monday; the synthetic calendar shifts with it.
    f = f.drop(f.index[130])
    f["i"] = np.arange(len(f))
    wk = weekly_reference(f)
    first = wk.index[wk.reason.eq("estimated")][0]
    j = f.index.get_loc(first)
    spread = (f.h5_nav.pct_change() - f.ridge_nav.pct_change()).iloc[1:j]
    assert wk.at[first, "asof_close"] == f.index[j - 1]
    assert wk.at[first, "multiplier"] == pytest.approx(
        spread.iloc[-20:].std() / spread.iloc[-120:].std()
    )
    assert wk.loc[wk.reason.eq("warmup"), "multiplier"].eq(1).all()
    tuesday = pd.Timestamp("2021-07-06")
    assert wk.at[tuesday, "asof_close"] == pd.Timestamp("2021-07-02")
    changed = f.copy()
    changed.loc[first:, "h5_nav"] *= 1.8
    pd.testing.assert_frame_equal(weekly_reference(changed).loc[:first], wk.loc[:first])
    assert wk.index.to_period("W-SUN").is_unique


def test_reference_flat_long_and_current_flat_short():
    f = reference()
    f["h5_nav"] = f["ridge_nav"]
    assert weekly_reference(f).iloc[-1].reason == "flat_long"
    assert weekly_reference(f).iloc[-1].multiplier == 1
    f = reference()
    f.iloc[-35:, f.columns.get_loc("h5_nav")] = 125
    assert weekly_reference(f).iloc[-1].multiplier == pytest.approx(0, abs=1e-7)
    assert adaptive_width(5, 1.4) == 7
    assert adaptive_width(30, 4) == 50
    assert adaptive_width(0, 10) == 0
    with pytest.raises(ValueError):
        adaptive_width(5, np.nan)


@pytest.mark.parametrize(
    "fault", ["missing_session", "missing_nav", "duplicate", "transfer", "zero_nav"]
)
def test_reference_gaps_and_cashflows_fail(fault):
    f = reference()
    if fault == "missing_session":
        f = f.drop(f.index[140])
    elif fault == "duplicate":
        f = pd.concat([f, f.iloc[-1:]])
    else:
        column, value = {
            "missing_nav": ("h5_nav", np.nan),
            "transfer": ("net_to_ridge", 1),
            "zero_nav": ("ridge_nav", 0),
        }[fault]
        f.loc[f.index[140], column] = value
    with pytest.raises(ValueError):
        weekly_reference(f)


def test_frequency_control_tie_order_and_missing_width():
    f = pd.DataFrame({"trigger_days": 12, "withheld_turnover": 0.5}, index=range(51))
    f.loc[[3, 7, 9], "trigger_days"] = 5
    f.loc[9, "withheld_turnover"] = 0.25
    assert frequency_matched_width(f, 5, 0.25) == 9
    assert frequency_matched_width(f, 5, 0.5) == 3
    with pytest.raises(ValueError):
        frequency_matched_width(f.drop(50), 5, 0.5)


def test_lagged_cap_cent_floor_and_inherited_stock():
    assert buy_headroom_cents(0, 500_000_000, 500_000_000, 0) == 0
    assert buy_headroom_cents(1, 3, 100, 25) == 8
    assert buy_headroom_cents(80, 100, 1000, 850) == 0
    with pytest.raises(ValueError):
        buy_headroom_cents(10, 0, 100, 0)

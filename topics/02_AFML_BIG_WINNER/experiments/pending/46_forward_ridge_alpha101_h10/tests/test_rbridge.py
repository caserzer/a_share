"""EP46 registration checks for the exact EP43 retention boundary."""

from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4] / "src"))
sys.path.insert(0, str(HERE.parents[1] / "code"))
from rbridge import prepare_rbridge, replay_rbridge


def make_market(days, securities):
    price = np.ones((days, securities))
    buy = np.ones_like(price, dtype=np.uint8)
    sell = buy.copy()
    return SimpleNamespace(
        n=securities,
        days=pd.bdate_range("2021-01-04", periods=days),
        planes=(price, price.copy(), buy, sell, np.empty((0, 3), dtype=np.int32)),
    )


def test_prefix_and_original_universe():
    market = make_market(5, 300)
    ranks = np.full((5, 300), -1, dtype=int)
    for i, n in enumerate([299, 289, 290, 0, 6]):
        ranks[i, :n] = np.arange(n)
    prefix, audit = prepare_rbridge(market, ranks)
    assert audit.eligible_count.tolist() == [299, 289, 290, 0, 6]
    assert audit.denom.tolist() == [29, 28, 29, 0, 0]
    assert audit.keep_rank.tolist() == [40, 38, 40, 0, 0]
    for i, bound in enumerate(audit.keep_rank):
        assert np.array_equal(prefix[i, :bound], ranks[i, :bound])
        assert (prefix[i, bound:] == -1).all()


def test_full_rank_reference_against_frozen_ledger():
    market = make_market(33, 90)
    ranks = np.full((33, 90), -1, dtype=np.int32)
    for i in range(33):
        ranks[i, :60] = np.roll(np.arange(60), i % 7)
    # On phase 0 expiry, stock 0 is just inside the nine-name retention limit;
    # stock 1 is just outside. Stock 6 is a fresh, blocked buy in the refill.
    ranks[10, :60] = [6, 7, 8, 9, 10, 11, 12, 13, 0, 1, 2, 3, 4, 5, *range(14, 60)]
    market.planes[2][10, [0, 6]] = 0
    market.planes[3][10, 1] = 0
    # K=0 liquidates due inventory; N<K keeps unused slots as cash.
    ranks[11, 6:] = -1
    ranks[12, 3:] = -1
    ranks[13] = -1
    denom = np.count_nonzero(ranks >= 0, axis=1) // 10
    denom[12] = 10
    daily, events, audit = replay_rbridge(market, ranks, 0, 32, denom=denom)
    assert len(daily) == 33
    for day in range(23):
        phase = day % 10
        # Recover entering inventory solely from completed earlier orders.
        before = events[(events.phase == phase) & (events.day < day)]
        latest = before.drop_duplicates("stock", keep="last")
        holdings = set(latest.loc[latest.units > 0, "stock"])
        full = ranks[day, ranks[day] >= 0].tolist()
        k = denom[day]
        bound = min(len(full), int(np.ceil(1.35 * k)))
        retained = [stock for stock in full[:bound] if stock in holdings]
        expected = (retained + [stock for stock in full if stock not in retained])[:k]
        now = events[(events.phase == phase) & (events.day == day)]
        assert set(now.loc[now.target > 0, "stock"]) == set(expected)
    turn = events[(events.day == 10) & (events.phase == 0)].set_index("stock")
    assert turn.loc[0, "units"] > 0 and turn.loc[0, "due"] == 20
    assert (
        turn.loc[1, "units"] > 0
        and turn.loc[1, "due"] == 10
        and turn.loc[1, "target"] == 0
    )
    assert turn.loc[6, "units"] == 0 and turn.loc[6, "blocked"] > 0
    assert audit.loc[market.days[10], "eligible_count"] == 60
    assert daily.selected.iloc[11] == 0 and daily.selected.iloc[12] == 3
    assert daily.empty_budget.iloc[12] > 0 and daily.selected.iloc[13] == 0
    pd.testing.assert_series_equal(
        daily.fee,
        events.groupby("day")
        .fee.sum()
        .reindex(range(33), fill_value=0)
        .set_axis(daily.index),
        check_names=False,
    )


@pytest.mark.parametrize("row", [[0, 1, -1, 3], [0, 1, 9, -1], [0, 1, 1, 2]])
def test_full_rank_validation_including_truncated_tail(row):
    with pytest.raises(ValueError):
        prepare_rbridge(make_market(1, 4), [row], denom=1)


@pytest.mark.parametrize(
    ("source", "score", "days", "mismatch"),
    [
        ("42_regime_ridge_tree_alpha/state/results/scores.parquet", "R", 1389, 370),
        (
            "45_alpha101_long_leg_and_exposure/followup_r2/results/scores.parquet",
            "B10",
            1391,
            371,
        ),
    ],
)
def test_scalar_retention_cannot_match_historical_rank_limits(
    source, score, days, mismatch
):
    panel = pd.read_parquet(HERE.parents[2] / source, columns=["signal_date", score])
    valid = panel.signal_date.between("2021-01-08", "2026-10-09") & np.isfinite(
        panel[score]
    )
    count = panel.loc[valid].groupby("signal_date").size()
    slots = count // 10
    cutoff = np.ceil(1.35 * slots)
    assert len(count) == days
    assert np.count_nonzero(np.ceil(0.135 * count) != cutoff) == mismatch
    # To hit every ceil(b*N), b must exceed all lower bounds and stay at or
    # below every upper bound (all observed cutoffs strictly exceed K).
    assert (cutoff > slots).all() and (cutoff < count).all()
    assert ((cutoff - 1) / count).max() >= (cutoff / count).min()

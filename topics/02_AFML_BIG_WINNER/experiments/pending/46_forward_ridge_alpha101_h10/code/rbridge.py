"""EP46 historical Rbridge adapter for the frozen EP45 staggered ledger."""

import numpy as np
import pandas as pd

from afml_big_winner.backtest import staggered


def prepare_rbridge(market, full_ranks, denom=None):
    """Return a padded prefix and the original universe, budget and cutoff per open.

    Rows must contain the full, distinct eligible ranking followed by -1 padding.
    A row containing only padding represents an empty eligibility set. Upstream
    data outages require a separate decision/receipt; never encode them as N=0.
    """
    ranks = np.asarray(full_ranks)
    if ranks.ndim != 2 or ranks.shape[0] != len(market.days):
        raise ValueError("expected one full ranking row per market day")
    if not np.issubdtype(ranks.dtype, np.integer):
        raise ValueError("ranking indices must be integers")
    if ((ranks < -1) | (ranks >= market.n)).any():
        raise ValueError("security index is outside the market universe")
    if ((ranks[:, :-1] == -1) & (ranks[:, 1:] != -1)).any():
        raise ValueError("only trailing -1 padding is permitted")
    sorted_ranks = np.sort(ranks, axis=1)
    if (
        (sorted_ranks[:, 1:] >= 0) & (sorted_ranks[:, 1:] == sorted_ranks[:, :-1])
    ).any():
        raise ValueError("a security occurs twice in an eligible ranking")

    eligible_count = np.count_nonzero(ranks >= 0, axis=1)
    seats = (
        eligible_count // 10
        if denom is None
        else np.broadcast_to(denom, eligible_count.shape)
    )
    if (
        not np.issubdtype(seats.dtype, np.integer)
        or (seats < 0).any()
        or (seats > np.iinfo(np.int32).max).any()
    ):
        raise ValueError("denom must contain nonnegative int32-sized seat budgets")
    # Match std::ceil(1.35 * k) in EP43 decision.hpp.
    keep_rank = np.minimum(eligible_count, np.ceil(1.35 * seats).astype(np.int64))
    prefix = np.where(np.arange(ranks.shape[1]) < keep_rank[:, None], ranks, -1)
    audit = pd.DataFrame(
        {"eligible_count": eligible_count, "denom": seats, "keep_rank": keep_rank},
        index=market.days.rename("date"),
    )
    return prefix, audit


def replay_rbridge(
    market, full_ranks, start, end, fees=(0.001, 0.002), *, denom=None, orders=True
):
    """Replay ten H10 sleeves; return daily NAV, orders and the full-universe audit."""
    prefix, audit = prepare_rbridge(market, full_ranks, denom)
    # The cutoff contains at least min(K, N) distinct names, enough for every
    # possible refill after retained holdings have been given first priority.
    daily, events = staggered.replay(
        market,
        prefix,
        start,
        end,
        fees,
        denom=audit.denom.to_numpy(),
        hold=10,
        sleeves=10,
        buffer=1.0,
        orders=orders,
    )
    return daily, events, audit

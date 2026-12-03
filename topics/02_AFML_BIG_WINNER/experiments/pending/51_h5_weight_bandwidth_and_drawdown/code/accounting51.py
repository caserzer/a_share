"""EP51 common-window fund attribution and dated drawdown paths."""

from typing import NamedTuple

import numpy as np
import pandas as pd


BUCKETS = ("ridge", "h5", "reserve")


def _ordinary_dates(dates):
    if (
        not isinstance(dates, pd.DatetimeIndex)
        or dates.empty
        or dates.hasnans
        or not dates.is_unique
        or not dates.is_monotonic_increasing
        or not dates.is_normalized
    ):
        raise ValueError("Expected strictly ordered ordinary-close dates")


def _periods(book, daily):
    balances = book[[leg + "_nav" for leg in BUCKETS]].to_numpy(dtype=float)
    nav = book.nav.to_numpy(dtype=float)
    transfers = book.net_to_ridge.to_numpy(dtype=float)
    if (
        not np.isfinite(balances).all()
        or (balances < 0).any()
        or not np.isfinite(nav).all()
        or (nav <= 0).any()
        or not np.isfinite(transfers).all()
        or (np.abs(balances.sum(axis=1) - nav) >= 0.005).any()
    ):
        raise ValueError(
            "Three bucket balances must reconcile to each fund NAV within half a cent"
        )
    if (balances[:, 2] != balances[0, 2]).any():
        raise ValueError("The independent cash reserve is locked and earns zero")
    # Opening snapshots already contain that day's transfer. Subsequent transfers
    # belong to their effective day, with equal and opposite signs in the two legs.
    flow = np.column_stack((transfers[1:], -transfers[1:], np.zeros(len(book) - 1)))
    start, end = balances[:-1], balances[1:]
    if not daily:
        start, end, flow = start[:1], end[-1:], flow.sum(axis=0, keepdims=True)
    pnl = end - start - flow
    fund_change = np.diff(nav) if daily else nav[-1:] - nav[0]
    if (np.abs(pnl.sum(axis=1) - fund_change) >= 0.005).any():
        raise ValueError(
            "Bucket P&L must reconcile to the actual fund change within half a cent"
        )
    rate = np.divide(pnl, start, out=np.full(start.shape, np.nan), where=start > 0)
    return start / nav[0], rate, pnl / nav[0]


def bucket_attribution(candidate, reference, *, daily=False):
    """Candidate minus reference over aligned closes. Both use their own first NAV as numeraire."""
    dates = candidate.index
    _ordinary_dates(dates)
    if len(dates) < 2 or not dates.equals(reference.index):
        raise ValueError(
            "Common attribution window needs aligned opening and ending closes"
        )
    wc, rc, cc = _periods(candidate, daily)
    wr, rr, cr = _periods(reference, daily)
    both = (wc > 0) & (wr > 0)
    rate = np.zeros_like(wc)
    rate[both] = (wc[both] + wr[both]) * (rc[both] - rr[both]) / 2
    weight = np.where(wc > 0, cc, 0) - np.where(wr > 0, cr, 0)
    weight[both] = (rc[both] + rr[both]) * (wc[both] - wr[both]) / 2
    # P&L earned by a leg funded after the interval opened has no observable
    # opening-capital return. Preserve that amount even if its opening weight is zero.
    flow_residual = np.where(wc == 0, cc, 0) - np.where(wr == 0, cr, 0)
    gap = cc - cr
    if not np.allclose(rate + weight + flow_residual, gap, rtol=1e-12, atol=1e-12):
        raise ArithmeticError("Bucket attribution did not close")
    index = pd.MultiIndex.from_product(
        [dates[1:] if daily else dates[-1:], BUCKETS], names=["end", "leg"]
    )
    columns = {
        "candidate_weight_on_base": wc,
        "reference_weight_on_base": wr,
        "candidate_leg_return": rc,
        "reference_leg_return": rr,
        "candidate_contribution": cc,
        "reference_contribution": cr,
        "return_gap": gap,
        "rate_effect": rate,
        "weight_effect": weight,
        "midperiod_funding_residual": flow_residual,
        "extra_depth": -gap,
    }
    return pd.DataFrame(
        {name: value.ravel() for name, value in columns.items()}, index=index
    )


class Drawdown(NamedTuple):
    depth: float
    peak: pd.Timestamp
    trough: pd.Timestamp
    recovery: pd.Timestamp | None
    cutoff: pd.Timestamp
    valuations: int


def path_drawdown(nav):
    """Earliest tied peak/trough and first subsequent observation recovering that peak."""
    dates = nav.index
    if (
        not isinstance(dates, pd.DatetimeIndex)
        or dates.empty
        or dates.hasnans
        or not dates.is_unique
        or not dates.is_monotonic_increasing
        or not np.isfinite(nav).all()
        or nav.iloc[0] <= 0
        or (nav < 0).any()
    ):
        raise ValueError("Invalid dated fund valuation path")
    depth = 1 - nav / nav.cummax()
    trough = depth.idxmax()
    peak = nav.loc[:trough].idxmax()
    recovered = nav.loc[trough:].iloc[1:]
    recoveries = recovered.index[recovered >= nav.at[peak]]
    return Drawdown(
        float(depth.at[trough]),
        peak,
        trough,
        recoveries[0] if len(recoveries) else None,
        dates[-1],
        len(nav),
    )


def full_absolute_mdd(initial_cny, ordinary_closes, terminal_date, terminal_open_cny):
    """Account-specific initial capital, all ordinary closes, then eligible terminal open."""
    dates = ordinary_closes.index
    _ordinary_dates(dates)
    terminal = pd.Timestamp(terminal_date)
    if terminal != terminal.normalize() or terminal <= dates[-1]:
        raise ValueError("Terminal opening session must follow the last ordinary close")
    opening = pd.Timedelta(hours=9, minutes=30)
    nav = ordinary_closes.copy()
    nav.index = dates + pd.Timedelta(hours=15)
    initial = pd.Series([initial_cny], index=[dates[0] + opening])
    last = pd.Series([terminal_open_cny], index=[terminal + opening])
    return path_drawdown(pd.concat([initial, nav, last]))

"""Reference contract operations for EP48 Follow-up Revision 1 diagnostics and experiments."""

from dataclasses import dataclass, replace
from fractions import Fraction
from math import isfinite
import numpy as np


def verify_reconstructed_positions(
    shares: np.ndarray,
    pending: np.ndarray,
    replay_shares: np.ndarray,
    replay_pending: np.ndarray,
    sealed_position_count: int,
) -> None:
    """Compare one day's phase-by-security quantities on identical labeled axes."""
    arrays = [np.asarray(a) for a in (shares, pending, replay_shares, replay_pending)]
    if arrays[0].ndim != 2 or any(a.shape != arrays[0].shape for a in arrays):
        raise ValueError("Align phase and security axes before reconciling positions")
    for a in arrays:
        if (
            not np.isfinite(a).all()
            or np.any(a < 0)
            or not np.array_equal(a, np.rint(a))
        ):
            raise ValueError("Custody quantities must be nonnegative integer shares")
    custody, unlisted, ref_custody, ref_unlisted = arrays
    if not np.array_equal(custody, ref_custody) or not np.array_equal(
        unlisted, ref_unlisted
    ):
        raise ValueError("Reconstructed custody and pending shares differ from replay")
    distinct_names = np.any((custody > 0) | (unlisted > 0), axis=0).sum()
    if distinct_names != sealed_position_count:
        raise ValueError("Held security count differs from the sealed daily account")


@dataclass(frozen=True)
class DailyActiveDecomposition:
    total_active: float
    cash_drag: float
    beta_departure: float
    sector_contributions: dict[str, float]
    within_sector_style: float
    idiosyncratic_selection: float
    intraday_rebalance: float
    uncovered: float
    benchmark_replication: float
    custody_valuation: float
    realized_fee_drag: float
    closure_error: float


def decompose_daily_active_return(
    *,
    gross_portfolio_return: float,
    static_custody_return: float,
    intraday_trade_contribution: float,
    fee_rate_of_prev_nav: float,
    benchmark_return: float,
    portfolio_weights_prev: np.ndarray,
    benchmark_weights_prev: np.ndarray,
    security_returns: np.ndarray,
    security_betas_prev: np.ndarray,
    sectors_prev: np.ndarray,
    style_ranks_prev: np.ndarray,
    regression_weights_prev: np.ndarray,
) -> DailyActiveDecomposition:
    """Attribute close-to-close active return using previous-close NAV weights.

    Vectors span the full benchmark, holdings and signal pool. Regression weights
    are free-float caps in the signal pool and zero elsewhere. Empty sector
    labels, missing exposures and sectors without a covered benchmark constituent
    enter the uncovered bucket. Static custody P&L and trade P&L are independent
    ledger inputs in units of previous NAV.
    """
    p, b, r, beta, fit_weight = [
        np.asarray(v, dtype=float)
        for v in (
            portfolio_weights_prev,
            benchmark_weights_prev,
            security_returns,
            security_betas_prev,
            regression_weights_prev,
        )
    ]
    sectors = np.asarray(sectors_prev, dtype=object)
    x = np.asarray(style_ranks_prev, dtype=float)
    if p.ndim != 1 or any(
        v.shape != p.shape for v in (b, r, beta, fit_weight, sectors)
    ):
        raise ValueError("Stock vectors must share one dimension")
    if x.shape != (len(p), 5):
        raise ValueError("Provide five style ranks per stock")
    if not all(np.isfinite(v).all() and (v >= 0).all() for v in (p, b, fit_weight)):
        raise ValueError("Weights must be finite and nonnegative")
    if not all(
        isfinite(v)
        for v in (
            gross_portfolio_return,
            static_custody_return,
            intraday_trade_contribution,
            fee_rate_of_prev_nav,
            benchmark_return,
        )
    ):
        raise ValueError("Missing daily return or ledger input")
    equity = p.sum()
    if equity > 1 + 1e-9 or abs(b.sum() - 1) > 1e-9:
        raise ValueError("Use actual stock NAV weights and the full benchmark weights")
    if np.any(~np.isfinite(r) & ((p > 0) | (b > 0))):
        raise ValueError("Missing return for a held stock or benchmark constituent")
    known_sector = np.array([isinstance(g, str) and bool(g) for g in sectors])
    complete = (
        known_sector & np.isfinite(r) & np.isfinite(beta) & np.isfinite(x).all(axis=1)
    )
    benchmark_sectors = sorted(set(sectors[complete & (b > 0)]))
    covered = complete & np.isin(sectors, benchmark_sectors)
    fit = complete & (fit_weight > 0)
    y = r - beta * benchmark_return

    # Removing the WLS-weighted industry means is equivalent to fitting industry
    # dummies with the five slopes. The response has already removed market beta.
    x_fit, y_fit = x[fit].copy(), y[fit].copy()
    fit_sectors, fit_weights = sectors[fit], fit_weight[fit]
    for sector in set(fit_sectors):
        rows = fit_sectors == sector
        weights = fit_weights[rows]
        x_fit[rows] -= np.average(x_fit[rows], weights=weights, axis=0)
        y_fit[rows] -= np.average(y_fit[rows], weights=weights)
    sqrt_w = np.sqrt(fit_weights)
    slopes, _, rank, _ = np.linalg.lstsq(
        x_fit * sqrt_w[:, None], y_fit * sqrt_w, rcond=None
    )
    if rank != x.shape[1]:
        raise ValueError("Five within-industry style returns are not identifiable")

    delta = p - equity * b
    beta_effect = float(delta[covered] @ beta[covered]) * benchmark_return
    sector_contributions = {}
    style = selection = 0.0
    for sector in benchmark_sectors:
        rows = covered & (sectors == sector)
        sector_mean = np.average(y[rows], weights=b[rows])
        mean_ranks = np.average(x[rows], weights=b[rows], axis=0)
        stock_style = (x[rows] - mean_ranks) @ slopes
        sector_contributions[sector] = float(delta[rows].sum() * sector_mean)
        style += float(delta[rows] @ stock_style)
        selection += float(delta[rows] @ (y[rows] - sector_mean - stock_style))

    priced = np.isfinite(r)
    uncovered = ~covered & priced
    cash_drag = -(1 - equity) * benchmark_return
    replication = equity * (b[priced] @ r[priced] - benchmark_return)
    custody = static_custody_return - p[priced] @ r[priced]
    unassigned = float(delta[uncovered] @ r[uncovered])
    active = gross_portfolio_return - fee_rate_of_prev_nav - benchmark_return
    explained = (
        cash_drag
        + beta_effect
        + sum(sector_contributions.values())
        + style
        + selection
        + intraday_trade_contribution
        + unassigned
        + replication
        + custody
        - fee_rate_of_prev_nav
    )
    error = float(active - explained)
    if abs(error) >= 1e-10:
        raise ValueError(f"Daily attribution does not reconcile to the ledger: {error}")
    return DailyActiveDecomposition(
        total_active=float(active),
        cash_drag=float(cash_drag),
        beta_departure=beta_effect,
        sector_contributions=sector_contributions,
        within_sector_style=style,
        idiosyncratic_selection=selection,
        intraday_rebalance=intraday_trade_contribution,
        uncovered=unassigned,
        benchmark_replication=float(replication),
        custody_valuation=float(custody),
        realized_fee_drag=-fee_rate_of_prev_nav,
        closure_error=error,
    )


def classify_macro_quadrant(index_ret_60d: float, activity_ratio_120d: float) -> str:
    """Ex-ante 4-quadrant market state classifier at signal close t."""
    if not (isfinite(index_ret_60d) and isfinite(activity_ratio_120d)):
        return "UNKNOWN"
    bull = index_ret_60d >= 0.0
    high_act = activity_ratio_120d > 1.0
    if bull and high_act:
        return "Q1_Bull_HighAct"
    if bull and not high_act:
        return "Q2_Bull_LowAct"
    if not bull and high_act:
        return "Q3_Bear_HighAct"
    return "Q4_Bear_LowAct"


@dataclass(frozen=True)
class SwitchSession:
    event_start: int
    cluster_start: int
    origin: str
    destination: str
    session: int
    lag: int


def regime_switch_sessions(execution_states: list[str]) -> list[SwitchSession]:
    """Assign each execution date in one segment to at most one switch.

    Each label is known at the previous close. Event day 1 is the execution
    session itself. Overlapping untruncated 20-session event windows form a
    cluster, including chains of overlaps.
    """
    rows = []
    event = None
    cluster = last_event = None
    for i in range(1, len(execution_states)):
        previous, current = execution_states[i - 1 : i + 1]
        if "UNKNOWN" in (previous, current):
            event = None
            continue
        if current != previous:
            event = i
            if last_event is None or event - last_event >= 20:
                cluster = event
            last_event = event
        if event is not None and i - event < 20:
            rows.append(SwitchSession(event, cluster, execution_states[event - 1],
                                      current, i, i - event + 1))
    return rows


def count_disjoint_windows(neighbor_indices: list[int] | np.ndarray, horizon: int = 5) -> int:
    """Greedy count of mutually non-overlapping H-session windows among chosen neighbors."""
    if horizon <= 0:
        raise ValueError("horizon must be positive")
    ordered = sorted(int(idx) for idx in neighbor_indices)
    count = 0
    last = -horizon
    for idx in ordered:
        if idx >= last + horizon:
            count += 1
            last = idx
    return count


def factor_jaccard_turnover(prev_factors: set[str], curr_factors: set[str]) -> float:
    """Jaccard distance 1 - |A cap B| / |A cup B| between consecutive 10-factor sets."""
    union = prev_factors | curr_factors
    if not union:
        return 0.0
    return 1.0 - (len(prev_factors & curr_factors) / len(union))


def ood_guarded_score(
    knn_score: np.ndarray,
    static_score: np.ndarray,
    *,
    mean_neighbor_distance: float,
    prequarter_q90_distance: float,
    shrink_weight: float = 0.50,
) -> tuple[np.ndarray, bool | None]:
    """Return the score and OOD flag. Missing distance evidence uses static scores."""
    knn = np.asarray(knn_score, dtype=float)
    static = np.asarray(static_score, dtype=float)
    if knn.shape != static.shape:
        raise ValueError("Score arrays must match in shape")
    if not (0.0 <= shrink_weight <= 1.0):
        raise ValueError("shrink_weight must lie in [0, 1]")
    if not (isfinite(mean_neighbor_distance) and isfinite(prequarter_q90_distance)):
        return static.copy(), None
    if mean_neighbor_distance > prequarter_q90_distance:
        return (1.0 - shrink_weight) * knn + shrink_weight * static, True
    return knn.copy(), False


@dataclass(frozen=True)
class CorridorTransferState:
    direction: str | None = None
    remaining_cents: int = 0
    ridge_earmarked_cents: tuple[int, ...] = (0,) * 10
    h5_earmarked_cents: tuple[int, ...] = (0,) * 5


def evaluate_corridor_close(
    state: CorridorTransferState,
    ridge_nav_cents: int,
    h5_nav_cents: int,
    *,
    lower_share: float = 0.65,
    upper_share: float = 0.75,
    target_share: float = 0.70,
    trigger: str = "band",
) -> CorridorTransferState:
    """Evaluate a close, counting each leg's earmarks in its supplied NAV once.

    'scheduled' issues the annual or cut-only instruction irrespective of the
    band. 'monitor' can cancel an outstanding instruction but cannot open one.
    """
    if trigger not in ("band", "scheduled", "monitor"):
        raise ValueError("Unknown transfer trigger")
    total = ridge_nav_cents + h5_nav_cents
    if total <= 0:
        raise ValueError("Total NAV must be positive")
    ridge_share = ridge_nav_cents / total

    # Cancel remaining unsent balance once the leg has reached or crossed the 70% target.
    if state.direction == "ridge_to_h5" and ridge_share <= target_share:
        state = replace(state, direction=None, remaining_cents=0)
    elif state.direction == "h5_to_ridge" and ridge_share >= target_share:
        state = replace(state, direction=None, remaining_cents=0)

    if state.direction is not None or trigger == "monitor":
        return state

    # Use the registered decimal ratio; round a half-cent to the even cent.
    target_ridge = round(Fraction(str(target_share)) * total)
    deviation = ridge_nav_cents - target_ridge
    if deviation == 0 or (trigger == "band" and lower_share < ridge_share < upper_share):
        return state
    return replace(state, direction="ridge_to_h5" if deviation > 0 else "h5_to_ridge",
                   remaining_cents=abs(deviation))


def withhold_and_split_tranche(
    state: CorridorTransferState,
    active_sleeve_free_cash_cents: int,
) -> tuple[CorridorTransferState, int, tuple[int, ...]]:
    """Withhold settled cash from one naturally expiring active sleeve and split equally to recipient sleeves."""
    if state.direction is None:
        return state, 0, ()
    recipient = "h5_earmarked_cents" if state.direction == "ridge_to_h5" else "ridge_earmarked_cents"
    prior = getattr(state, recipient)
    recipient_sleeve_count = len(prior)
    if active_sleeve_free_cash_cents <= 0:
        return state, 0, (0,) * recipient_sleeve_count
    withheld = min(int(state.remaining_cents), int(active_sleeve_free_cash_cents))
    base, rem = divmod(withheld, recipient_sleeve_count)
    tranche = tuple(base + (1 if idx < rem else 0) for idx in range(recipient_sleeve_count))
    updated_earmarked = tuple(a + b for a, b in zip(prior, tranche))
    rem_after = state.remaining_cents - withheld
    next_state = replace(
        state,
        direction=state.direction if rem_after > 0 else None,
        remaining_cents=rem_after,
        **{recipient: updated_earmarked},
    )
    return next_state, withheld, tranche


def release_earmark_at_rotation(
    state: CorridorTransferState, leg: str, phase: int
) -> tuple[CorridorTransferState, int]:
    """Move the active sleeve's prior earmark to spendable cash before today's tranches."""
    if leg not in ("ridge", "h5"):
        raise ValueError("Unknown recipient leg")
    field = leg + "_earmarked_cents"
    balances = getattr(state, field)
    if not 0 <= phase < len(balances):
        raise ValueError("Invalid sleeve phase")
    amount = balances[phase]
    return replace(state, **{field: balances[:phase] + (0,) + balances[phase + 1:]}), amount

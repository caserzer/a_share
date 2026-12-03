"""Verify EP50 Follow-up Revision 1 manifest alongside sealed V1 and F0.2 continuous baselines."""

from collections import defaultdict
import argparse
import json
import sys

import numpy as np
import pandas as pd
import yaml
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LFS_PREFIX = b"version https://git-lfs.github.com/spec/v1\noid sha256:"


def sha256_or_lfs_oid(path: Path) -> str:
    with path.open("rb") as src:
        head = src.read(128)
    if head.startswith(LFS_PREFIX):
        return head.splitlines()[1].split(b":", 1)[1].decode("ascii").strip()
    with path.open("rb") as src:
        digest = sha256()
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def verify_manifest(receipt: Path, base_dir: Path | None = None) -> int:
    names = set()
    anchor = base_dir or ROOT
    for line in receipt.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, name = line.split(maxsplit=1)
        if name in names:
            raise ValueError(f"{receipt}: duplicate entry {name}")
        names.add(name)
        target = anchor / name
        if not target.exists():
            raise FileNotFoundError(f"{receipt}: missing registered file {name}")
        actual = sha256_or_lfs_oid(target)
        if actual != expected:
            raise ValueError(
                f"{receipt}: {name} checksum mismatch ({actual} != {expected})"
            )
    if not names:
        raise ValueError(f"Empty manifest {receipt}")
    return len(names)


def read_config():
    return yaml.safe_load((ROOT / "revisions/followup/1/config.yaml").read_text())


def verify_followup_registration(cfg):
    exp = cfg["experiment"]
    receipt = ROOT / exp["fingerprint"]
    files = {
        line.split(maxsplit=1)[1]
        for line in receipt.read_text().splitlines()
        if line.strip()
    }
    expected = set(cfg["sources"].values()) | {
        exp["protocol"],
        "revisions/followup/1/config.yaml",
        exp["verifier"],
        exp["contract_module"],
        exp["contract_tests"],
    }
    if files != expected:
        raise ValueError(
            f"Follow-up manifest coverage differs: {sorted(files ^ expected)}"
        )
    count = verify_manifest(receipt)
    verify_sealed_facts(cfg)
    return count


def verify_sealed_facts(cfg):
    """Select each sealed row by its account keys and check the printed precision."""
    src, facts = cfg["sources"], cfg["motivation"]["sealed_ep50_r1_facts"]
    accounts = pd.read_csv(ROOT / src["ep50_r1_accounts_csv"])
    p2 = pd.read_csv(ROOT / src["ep50_r1_p2_historical_csv"])
    paired = pd.read_csv(ROOT / src["ep50_r1_paired_csv"])
    verdicts = json.loads((ROOT / src["ep50_r1_verdicts_json"]).read_text())
    if {str(k): v for k, v in facts["primary_v1_verdicts"].items()} != verdicts:
        raise ValueError("Sealed V1 verdict mismatch")

    def check_row(frame, key, stated, fields):
        mask = pd.Series(True, index=frame.index)
        for col, val in key.items():
            mask &= frame[col].eq(val)
        rows = frame.loc[mask]
        if len(rows) != 1 or stated.keys() != fields.keys():
            raise ValueError(f"Missing or ambiguous historical fact: {key}")
        for label, (col, digits) in fields.items():
            actual = float(rows.iloc[0][col])
            if not np.isfinite(actual) or round(actual, digits) != stated[label]:
                raise ValueError(
                    f"Sealed fact mismatch: {key}, {label} {stated[label]} vs {actual}"
                )

    shared = dict(end_nav_CNY=("end_nav", 2), net=("net", 6), active_ir=("IR", 6))
    small = facts["ep50_5m_continuous_phase0_drift"]
    anchors = facts["ep50_20m_p2_continuous_1391"]
    if set(small) != {"raw_open", "D_close", "D_nextopen"} or set(anchors) != {
        "knn_band",
        "knn_drift",
        "staticQ_band",
    }:
        raise ValueError("Incomplete sealed account set")
    for clock, stated in small.items():
        check_row(
            accounts,
            dict(
                capital=5000000,
                spec="C5_scaled_nosub",
                phase=0,
                segment=0,
                variant="base",
                days=1391,
                clock=clock,
            ),
            stated,
            shared
            | dict(
                fill=("fill", 6), mean_cash=("mean_cash", 6), min_comm=("min_rate", 6)
            ),
        )
    for book, stated in anchors.items():
        check_row(
            p2,
            dict(book=book, days=1391),
            stated,
            shared | dict(beta=("beta", 6), te=("TE", 6)),
        )
    for field, capital, n, comparison in (
        (
            "sale_proceeds_reuse_m1_1_5m_bp_per_month",
            5000000,
            67,
            "D_close - D_close_no_reuse",
        ),
        (
            "raw_open_minus_d_close_5m_67m_bp_per_month",
            5000000,
            67,
            "raw_open - D_close",
        ),
        (
            "knn_band_minus_drift_20m_68m_bp_per_month",
            20000000,
            68,
            "knn_band - knn_drift",
        ),
    ):
        check_row(
            paired,
            dict(capital=capital, phase=0, comparison=comparison, stage="all", n=n),
            {field: facts[field]},
            {field: ("bp", 2)},
        )

    drawdowns = pd.read_csv(ROOT / src["seg1_drawdowns"])
    legs = pd.read_csv(ROOT / src["seg1_leg_gap"])
    required = {
        "EP49_20m_M2_liq",
        "2000000_raw_open_p0",
        "5000000_raw_open_p0",
        "5000000_D_close_p0",
        "5000000_D_nextopen_p0",
    }
    mdd = facts["seg1_mdd_signed_pct"]
    leg_gaps = facts["seg1_2m_minus_20m_leg_contribution_pp"]
    if set(mdd) != required or set(leg_gaps) != {"ridge", "h5"}:
        raise ValueError("Incomplete first-segment drawdown comparison")
    for book, value in mdd.items():
        check_row(drawdowns, dict(book=book), {"mdd": value}, {"mdd": ("mdd_pct", 2)})
    for leg, value in leg_gaps.items():
        check_row(
            legs, dict(leg=leg), {"gap": value}, {"gap": ("net_difference_pp", 2)}
        )


def _finite_values(frame, cols):
    arr = frame[list(cols)].to_numpy(dtype=float)
    if not np.isfinite(arr).all():
        raise ValueError(f"Non-finite value in {list(cols)}")
    return arr


def _max_error(actual, ref, fields, tolerance):
    """Use date AND source session ID, independent of the parquet dataframe index."""
    if len(actual) != len(ref) or not len(actual):
        raise ValueError("Calendar length mismatch")
    for d in (actual, ref):
        if (
            d.i.isna().any()
            or d.i.duplicated().any()
            or d.date.duplicated().any()
            or not d.i.is_monotonic_increasing
        ):
            raise ValueError("Invalid daily calendar")
    if not np.array_equal(actual.i, ref.i) or not np.array_equal(
        actual.date.astype(str), ref.date.astype(str)
    ):
        raise ValueError("Daily dates or session IDs differ")
    error = float(
        np.max(np.abs(_finite_values(actual, fields) - _finite_values(ref, fields)))
    )
    if error >= tolerance:
        raise ValueError(f"Daily reconciliation error {error} reaches {tolerance}")
    return error


def _whole(x):
    return np.isfinite(x) and int(x) == x


def verify_custody(
    daily,
    sleeves,
    positions,
    events,
    market,
    initial_cash,
    tolerance,
    float_roundoff=1e-7,
):
    """Replay fills, rights and transfers independently of engine balances and positions."""
    days = daily.i.to_list()
    n = len(initial_cash)
    ix = pd.MultiIndex.from_product([days, range(n)], names=["i", "sleeve"])
    cols = ["cash", "earmarked", "receivable", "stock_value"]
    if sleeves.duplicated(["i", "sleeve"]).any() or len(sleeves) != len(ix):
        raise ValueError("Expected one custody snapshot per trading day and sleeve")
    s = sleeves.set_index(["i", "sleeve"]).reindex(ix)
    expected = _finite_values(s, cols).reshape(len(days), n, len(cols))
    # Parent dividends and cash are floats in CNY. Only sub-microcent roundoff is tolerated.
    if (expected < -float_roundoff).any():
        raise ValueError("Negative sleeve custody balance")
    for f in (positions, events):
        if not f.i.isin(days).all() or not f.sleeve.isin(range(n)).all():
            raise ValueError("Unexpected custody day or sleeve")
    if (
        positions.duplicated(["i", "sleeve", "j"]).any()
        or events.duplicated(["i", "event_no"]).any()
    ):
        raise ValueError("Duplicate custody position or event ID")
    if not set(positions.j).issubset(range(len(market.symbols))):
        raise ValueError("Invalid custody security")
    obs = _finite_values(positions, ["shares", "pending"])
    if (obs < 0).any() or (obs != np.floor(obs)).any() or (obs.sum(axis=1) == 0).any():
        raise ValueError("Sparse custody requires positive listed or pending shares")
    event_cols = ["quantity", "price_CNY", "fee_CNY", "amount_CNY"]
    if len(events):
        values = _finite_values(events, event_cols)
        if (values[:, 1:] < 0).any() or (values[:, 0] != np.floor(values[:, 0])).any():
            raise ValueError("Invalid journal quantity, amount, fee or price")
    cash = np.array(initial_cash, dtype=float)
    earmark, claims = np.zeros(n), np.zeros(n)
    shares = {}
    pos_groups = {
        i: dict(((r.sleeve, r.j), (r.shares, r.pending)) for r in g.itertuples())
        for i, g in positions.groupby("i", sort=False)
    }
    log = events.sort_values(["i", "event_no"]).reset_index(drop=True)
    journal = log.groupby("i", sort=False).indices
    max_err = 0.0
    day_cols = [
        "nav",
        "cash",
        "stock_value",
        "receivable",
        "ridge_nav",
        "earmarked",
        "fee",
        "buy",
        "sell",
    ]
    registered = _finite_values(daily, day_cols)
    for idx, i in enumerate(days):
        transfer = fees = 0.0
        trade_values = defaultdict(float)
        for e in log.iloc[journal.get(i, [])].itertuples():
            p, j, q = int(e.sleeve), e.j, int(e.quantity)
            px, fee, money = e.price_CNY, e.fee_CNY, e.amount_CNY
            if e.kind in ("trade", "share_entitlement", "listing", "conversion"):
                if not _whole(j) or not 0 <= j < len(market.symbols) or money != 0:
                    raise ValueError(
                        "Invalid journal security or unexpected cash amount"
                    )
                key = p, int(j)
                listed, pending = shares.get(key, (0, 0))
                if e.kind == "trade":
                    if px <= 0:
                        raise ValueError("Trade requires an execution price")
                    listed += q
                    cash[p] -= q * px + fee
                    fees += fee
                    trade_values[j] += q * px
                else:
                    if fee or px or (e.kind != "conversion" and q < 0):
                        raise ValueError("Invalid share action")
                    if e.kind in ("conversion", "listing"):
                        listed += q
                    if e.kind == "share_entitlement":
                        pending += q
                    elif e.kind == "listing":
                        pending -= q
                if min(listed, pending) < 0:
                    raise ValueError("Negative reconstructed share balance")
                if listed or pending:
                    shares[key] = listed, pending
                else:
                    shares.pop(key, None)
            else:
                if q or px or fee:
                    raise ValueError("Unexpected security movement on cash event")
                if e.kind == "dividend_entitlement":
                    claims[p] += money
                elif e.kind == "dividend_payment":
                    claims[p] -= money
                    cash[p] += money
                elif e.kind == "transfer_out":
                    cash[p] -= money
                    transfer -= money
                elif e.kind == "earmark_in":
                    earmark[p] += money
                    transfer += money
                elif e.kind == "release":
                    earmark[p] -= money
                    cash[p] += money
                else:
                    raise ValueError(f"Unknown journal event {e.kind}")
        if shares != pos_groups.get(i, {}):
            raise ValueError(f"Listed or pending share mismatch on {i}")
        if (
            abs(transfer) >= tolerance
            or cash.min() < -float_roundoff
            or earmark.min() < -float_roundoff
            or claims.min() < -float_roundoff
        ):
            raise ValueError(
                f"Unbalanced transfer or negative reconstructed balance on {i}"
            )
        marks = market.op[i] if i == days[-1] else market.cl[i]
        stocks = np.zeros(n)
        for (p, j), (listed, pending) in shares.items():
            if not np.isfinite(marks[j]) or marks[j] <= 0:
                raise ValueError(f"Missing frozen valuation on {i}, {j}")
            stocks[p] += (listed + pending) * marks[j]
        rebuilt = np.column_stack([cash, earmark, claims, stocks])
        nav = rebuilt.sum(axis=1)
        buys = sum(max(v, 0) for v in trade_values.values())
        sells = -sum(min(v, 0) for v in trade_values.values())
        account = np.array(
            [
                nav.sum(),
                (cash + earmark).sum(),
                stocks.sum(),
                claims.sum(),
                nav[:10].sum(),
                earmark.sum(),
                fees,
                buys,
                sells,
            ]
        )
        max_err = max(
            max_err,
            np.max(np.abs(expected[idx] - rebuilt)),
            np.max(np.abs(registered[idx] - account)),
        )
        if max_err >= tolerance:
            raise ValueError(f"Sleeve or account reconciliation error {max_err} on {i}")
    return float(max_err)


def _market(cfg):
    code = (ROOT / cfg["sources"]["ep48f_state_books_code"]).resolve().parent
    sys.path.insert(0, str(code))
    try:
        import common48f

        return common48f.parent.Market("300")
    finally:
        sys.path.remove(str(code))


def compare_segment_to_continuous(d5, seg, settings):
    """Check common closes and report the nine roll-suppression dates separately."""
    fields = settings["parity_fields_5m"]
    tol = settings["reconciliation_gate"]["amount_abs_error_strictly_below_CNY"]
    n = settings["seg1_ordinary_prefix_sessions"]
    if str(d5.date.iloc[n - 1]) != settings["seg1_ordinary_prefix_through"]:
        raise ValueError("5M drift comparable prefix date mismatch")
    err = _max_error(d5.iloc[:n], seg.iloc[:n], fields, tol)
    long_tail = d5.iloc[n : len(seg) - 1].reset_index(drop=True)
    short_tail = seg.iloc[n:-1].reset_index(drop=True)
    dates = settings["seg1_winddown_sessions"]
    if any(t.date.astype(str).tolist() != dates for t in (short_tail, long_tail)):
        raise ValueError("5M drift wind-down date mismatch")
    if not np.array_equal(long_tail.i, short_tail.i):
        raise ValueError("5M drift wind-down session IDs differ")
    audit = long_tail[["i", "date"]].copy()
    diff_cols = fields + ["buy", "sell"]
    audit[diff_cols] = _finite_values(long_tail, diff_cols) - _finite_values(
        short_tail, diff_cols
    )
    for leg, h, offset in (("ridge", 10, 0), ("h5", 5, 10)):
        audit[f"{leg}_sleeve"] = (audit.i - seg.i.iloc[0]) % h + offset
        audit[f"{leg}_new_roll_exceeds_segment_end"] = audit.i + h > seg.i.iloc[-1]
    return err, audit.to_dict("records")


def verify_5m_continuous_parent_books(followup_results: Path):
    cfg = read_config()
    src = cfg["sources"]
    settings = cfg["F0_CONT"]["F0_2_parent_5m_continuous_books"]
    gate = settings["reconciliation_gate"]
    tol = gate["amount_abs_error_strictly_below_CNY"]
    fields = settings["parity_fields_5m"]
    root = followup_results / "F0"
    seg = pd.read_parquet(ROOT / src["ep49_5m_seg1_daily"])
    if (
        len(seg) != settings["same_end_drift_segment"]["sessions"]
        or str(seg.date.iloc[-1])
        != settings["same_end_drift_segment"]["through_terminal_open"]
    ):
        raise ValueError("Sealed segment calendar differs from registration")
    rec = pd.read_parquet(root / "replay_5m_drift_seg1_daily.parquet")
    stats = {"same_end_5m_max_error_CNY": _max_error(rec, seg, fields, tol)}
    market = _market(cfg)
    init = settings["initial_cash_per_sleeve_CNY"]
    cash = [init["ridge"]] * 10 + [init["h5"]] * 5
    for mode in ("drift", "band"):
        ref = pd.read_parquet(ROOT / src[f"ep48f_20m_{mode}_daily"])
        same20 = pd.read_parquet(root / f"replay_20m_{mode}_daily.parquet")
        core = settings["parity_fields_20m"]
        if (
            len(ref) != cfg["clock"]["continuous_expected_sessions"]
            or list(ref.date.iloc[[0, -1]].astype(str))
            != cfg["clock"]["continuous_span"]
        ):
            raise ValueError("Sealed continuous calendar differs from registration")
        stats[f"20m_{mode}_max_error_CNY"] = _max_error(
            same20, ref, core, gate["engine_20m_parity_abs_tolerance_CNY"]
        )
        prefix = f"M2_liq_5000000_{mode}_"
        d5, sleeves, positions, events = [
            pd.read_parquet(root / f"{prefix}{name}.parquet")
            for name in ("daily", "sleeves", "positions", "events")
        ]
        # Compare calendar only across capitals. Amount parity is checked within capital.
        if not np.array_equal(d5.i, ref.i) or not np.array_equal(
            d5.date.astype(str), ref.date.astype(str)
        ):
            raise ValueError("5M continuous calendar mismatch")
        stats[f"5m_{mode}_custody_max_error_CNY"] = verify_custody(
            d5,
            sleeves,
            positions,
            events,
            market,
            cash,
            tol,
            gate["parent_float_roundoff_CNY"],
        )
        if mode == "drift":
            err, tail = compare_segment_to_continuous(d5, seg, settings)
            stats["5m_continuous_prefix_max_error_CNY"] = err
            stats["winddown_continuous_minus_segment"] = tail
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--followup-results", type=Path, help="Verify delivered F0 books and journals"
    )
    args = parser.parse_args()
    v1_n = verify_manifest(ROOT / "registration.sha256", ROOT)
    r1_n = verify_manifest(ROOT / "execution_r1/delivery.sha256", ROOT / "execution_r1")
    fu_n = verify_followup_registration(read_config())
    print(
        f"EP50 follow-up V1: {fu_n} entries and sealed numeric facts verified. Parent V1: {v1_n}. Delivery: {r1_n}."
    )
    if args.followup_results is not None:
        print(
            json.dumps(
                verify_5m_continuous_parent_books(args.followup_results),
                ensure_ascii=False,
                indent=2,
            )
        )

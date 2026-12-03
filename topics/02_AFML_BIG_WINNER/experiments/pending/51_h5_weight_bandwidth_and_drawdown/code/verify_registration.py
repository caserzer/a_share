"""Check the EP51 seal, historical controls and the registered scenario inventory."""

from collections import Counter
from dataclasses import replace
from hashlib import file_digest
from pathlib import Path
import json
import subprocess
import sys

import numpy as np
import pandas as pd
import yaml

from accounting51 import bucket_attribution, full_absolute_mdd
from band51 import (
    BUY_SCALE_PCTS,
    ROOT,
    CorridorTransferState,
    close_instruction,
    corridor_leg_cents,
    diagnostic_arms,
    frequency_activity,
    grid,
    new_instruction_day,
    weekly_reference,
)

EP50 = ROOT.parent / "50_two_step_execution_and_shadow_book"
sys.path.insert(0, str(EP50 / "code"))
from verify_followup import verify_manifest  # noqa: E402


def require(condition, message):
    if not condition:
        raise ValueError(message)


def file_sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def check_manifest(cfg, paths):
    receipt = ROOT / cfg["experiment"]["manifest"]
    entries = {line.split(maxsplit=1)[1] for line in receipt.read_text().splitlines()}
    expected = set(cfg["experiment"]["local_signed_files"]) | set(
        cfg["sources"].values()
    )
    require(
        entries == expected, f"EP51 manifest coverage differs: {entries ^ expected}"
    )
    counts = {"EP51": verify_manifest(receipt, ROOT)}
    for name in (
        "ep50_r1_registration",
        "ep50_r1_delivery",
        "ep50_followup_registration",
        "ep50_followup_delivery",
        "ep48_delivery",
    ):
        path = paths[name]
        anchor = EP50 if name.endswith("registration") else path.parent
        counts[name] = verify_manifest(path, anchor)
    return counts


def check_inputs(cfg, paths):
    repo = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], cwd=EP50, text=True
        ).strip()
    )
    roots = {"home": Path.home(), "repo": repo}
    inputs = pd.read_csv(paths["ep50_inputs"])
    require(
        len(inputs) == 1528 and not inputs.duplicated(["base", "path"]).any(),
        "EP50 input coverage",
    )
    for row in inputs.itertuples():
        target = roots[row.base] / row.path
        require(
            target.stat().st_size == row.bytes and file_sha(target) == row.sha256,
            f"Materialized input mismatch: {row.path}",
        )
    industry = json.loads(paths["industry_receipt"].read_text())
    cache = (
        Path.home()
        / cfg["diagnostics"]["industry"]["membership_cache_relative_to_home"]
    )
    if cache.exists():
        require(
            file_sha(cache) == industry["membership_sha256"],
            "Industry membership hash mismatch",
        )
        industry_status = industry["quality"]
    else:
        industry_status = "missing_local_cache_report_UNKNOWN"
    return len(inputs), industry_status


def check_scenarios(cfg):
    matrix = cfg["matrix"]
    for field in ("target_h5_pct", "base_half_width_pp"):
        require(matrix[field] == {"first": 0, "last": 50, "step": 1}, field)
    arms = list(grid())
    counts = dict(Counter(arm.policy for arm in arms), total=len(arms))
    require(
        counts == matrix["nominal_rows"] and len(set(arms)) == len(arms),
        "Grid row coverage",
    )
    canonical = len({arm.canonical() for arm in arms})
    require(canonical == matrix["canonical_grid_accounts"], "Grid alias coverage")
    require(
        not matrix["realized_weight_cap_at_50pct"]
        and cfg["account"]["reported_phases"] == [0, 1],
        "Grid boundaries or phases",
    )
    diagnostics = list(diagnostic_arms())
    require(len(set(diagnostics)) == len(diagnostics), "Duplicate diagnostic keys")
    for name, count in Counter(name for name, _ in diagnostics).items():
        require(cfg["diagnostics"][name]["nominal"] == count, name)
    unique = len({arm for _, arm in diagnostics})
    scale = cfg["diagnostics"]["D3"]["search_scale_pct"]
    require(
        list(BUY_SCALE_PCTS)
        == list(range(scale["first"], scale["last"] - 1, scale["step"])),
        "D3 discrete search coverage",
    )
    require(
        unique == cfg["diagnostics"]["D3"]["controls_each_capped_and_uncapped"],
        "D3 coverage",
    )
    return {"nominal": counts, "canonical": canonical, "D3_pairs": unique}


def check_anchor(value, expected, name):
    require(
        np.isfinite(value) and abs(value - expected) < 0.005,
        f"{name}: {value} vs {expected}",
    )


def check_corridor(sleeve_path, log, account, anchors, phase):
    sleeves = pd.read_parquet(sleeve_path).sort_values(["i", "p"])
    np.testing.assert_array_equal(sleeves.i, np.repeat(log.i, 10))
    np.testing.assert_array_equal(sleeves.p, np.tile(np.arange(10), len(log)))
    values = [
        sleeves[k].to_numpy().reshape(-1, 10)
        for k in ("cash", "receivable", "stock_value", "earmark")
    ]
    state = CorridorTransferState(ridge_earmarked_cents=(0,) * 5)
    issued, outside = [], 0
    for idx, row in enumerate(log.itertuples()):
        old = state
        remaining = old.remaining_cents - row.withheld_cents
        require(remaining >= 0, f"Over-withholding at {row.date}")
        state = replace(
            old,
            direction=old.direction if remaining else None,
            remaining_cents=remaining,
        )
        ordinary = idx < len(log) - 1
        if ordinary:
            r, h = corridor_leg_cents(*(v[idx] for v in values), 5)
            outside += int(r / (r + h) <= 0.65 or r / (r + h) >= 0.75)
            state = close_instruction(state, r, h, 30, 5)
        event = new_instruction_day(
            old, state, row.withheld_cents, ordinary_close=ordinary
        )
        require(
            state.remaining_cents == row.remaining_cents
            and state.direction == (row.direction if pd.notna(row.direction) else None)
            and event == row.trigger,
            f"Sealed close instruction differs at {row.date}, phase {phase}",
        )
        if event:
            issued.append(state.remaining_cents)
    daily = (
        log.set_index("date").iloc[:-1][["trigger", "withheld_cents"]].join(account.nav)
    )
    activity = frequency_activity(daily, account.capital.iloc[0])
    require(
        issued[0] == anchors["first_proxy_band_instruction_cents"][phase]
        and activity.trigger_days.sum()
        == len(issued)
        == anchors["proxy_band_new_instruction_days"][phase]
        and outside == anchors["proxy_band_outside_days"][phase]
        and daily.withheld_cents.gt(0).sum()
        == anchors["proxy_band_withholding_days"][phase],
        f"Corridor activity and first instruction, phase {phase}",
    )
    return len(issued)


def check_full_drawdowns(books, sealed, expected_count):
    full = sealed.query("window == 'full' and series == 'nav'").set_index(
        "book", verify_integrity=True
    )
    require(set(books) == set(full.index), "Full drawdown book coverage")
    for name, book in books.items():
        result = full_absolute_mdd(
            book.capital.iloc[0], book.nav.iloc[:-1], book.index[-1], book.nav.iloc[-1]
        )
        require(
            result.valuations == expected_count
            and abs(result.depth - full.at[name, "mdd"]) < 1e-12,
            f"Sealed absolute MDD vs EP51 terminal-inclusive path: {name}",
        )
    return len(full)


def check_bucket_effects(candidate, reference, sealed):
    # These specific 70/30 historical books have no independent cash reserve.
    c, r = candidate.assign(reserve_nav=0), reference.assign(reserve_nav=0)
    by_leg = bucket_attribution(c, r).droplevel("end")
    days = bucket_attribution(c, r, daily=True)
    np.testing.assert_allclose(
        days.groupby("leg").return_gap.sum().reindex(by_leg.index),
        by_leg.return_gap,
        rtol=0,
        atol=1e-12,
    )
    np.testing.assert_allclose(
        by_leg.return_gap.sum(),
        c.nav.iloc[-1] / c.nav.iloc[0] - r.nav.iloc[-1] / r.nav.iloc[0],
        rtol=0,
        atol=1e-12,
    )
    for column, ratio in (
        ("extra_depth_leg_pp", "extra_depth"),
        ("pnl_rate_gap_depth_pp", "rate_effect"),
        ("weight_gap_depth_pp", "weight_effect"),
    ):
        sign = 1 if ratio == "extra_depth" else -1
        np.testing.assert_allclose(
            sign * 100 * by_leg.loc[sealed.index, ratio],
            sealed[column],
            rtol=0,
            atol=1e-9,
        )
    empty = pd.DataFrame(
        {
            "nav": r.nav.iloc[0],
            "ridge_nav": r.nav.iloc[0],
            "h5_nav": 0.0,
            "reserve_nav": 0.0,
            "net_to_ridge": 0.0,
        },
        index=r.index,
    )
    h5 = bucket_attribution(empty, r).xs("h5", level="leg").iloc[0]
    require(
        pd.isna(h5.candidate_leg_return)
        and h5.rate_effect == 0
        and abs(100 * h5.weight_effect + sealed.at["h5", "parent_contribution_pp"])
        < 1e-9,
        "Empty H5 allocation against sealed parent",
    )


def check_history(cfg, paths):
    acct, anchors = cfg["account"], cfg["historical_anchors"]
    start, end = map(pd.Timestamp, acct["common_peak_trough"])
    old = pd.read_csv(paths["ep48_old_summary"]).query(
        "arm == 'A' and capital == 5000000 and period == 'seg1'"
    )
    require(len(old) == 1, "Old Ridge book key")
    old = old.iloc[0]
    require(
        pd.Timestamp(old.peak).normalize() == start
        and pd.Timestamp(old.trough).normalize() == end,
        "Old Ridge peak or trough",
    )
    check_anchor(-100 * old.mdd, anchors["ep48_5m_A_seg1_mdd_pct"], "EP48 pure Ridge")
    curve = pd.read_parquet(
        paths["ep48_old_curves"],
        filters=[
            ("arm", "==", "A"),
            ("capital", "==", 5000000),
            ("period", "==", "seg1"),
        ],
    ).sort_values("time")
    native = pd.read_parquet(paths["ep48_old_native"]).sort_values("i")
    require(
        len(native) == 1001
        and len(curve) == len(native) + 1
        and curve.wealth.iloc[0] == 1,
        "Old Ridge native coverage",
    )
    require(
        np.array_equal(
            pd.to_datetime(curve.time.iloc[1:]).dt.normalize().values,
            pd.to_datetime(native.date).values,
        ),
        "Old Ridge date alignment",
    )
    np.testing.assert_allclose(
        curve.wealth.iloc[1:] * acct["capital_cny"], native.nav, rtol=0, atol=1e-6
    )
    require(
        abs((curve.wealth / curve.wealth.cummax() - 1).min() - old.mdd) < 1e-12,
        "Old Ridge native drawdown",
    )

    data = pd.read_parquet(paths["daily"])
    data["date"] = pd.to_datetime(data.date)
    books = {
        name: rows.set_index("date").sort_index() for name, rows in data.groupby("book")
    }
    ref_name = cfg["adaptive"]["common_reference_book"]
    ref = books[ref_name]
    dates = ref.index
    require(
        len(dates) == acct["session_count"]
        and dates.is_unique
        and (np.diff(ref.i) == 1).all(),
        "Reference calendar",
    )
    require(
        [str(dates[0].date()), str(dates[-1].date())] == acct["span"]
        and str(dates[-2].date()) == acct["last_ordinary_close"],
        "Terminal cutoffs",
    )
    ordinary = ref.iloc[:-1]
    ret_dates = ordinary.index[1:].to_period("M")
    first, last, months = acct["complete_months"]
    inside = ret_dates[(ret_dates >= pd.Period(first)) & (ret_dates <= pd.Period(last))]
    require(
        len(ordinary) == acct["ordinary_closes"]
        and len(ret_dates) == acct["ordinary_close_returns"]
        and len(inside) == acct["complete_month_return_days"]
        and len(inside.unique()) == months,
        "IR sample windows",
    )
    weekly = weekly_reference(ordinary)
    require(
        (weekly.asof_close.iloc[1:] < weekly.index[1:]).all(), "Future weekly source"
    )

    cor = pd.read_parquet(paths["corridor"])
    cor["date"] = pd.to_datetime(cor.date)
    expected = {
        "M2_liq_5000000_drift": anchors["ep50_5m_parent_seg1_mdd_pct"],
        "S20_knn_drift": anchors["ep50_20m_parent_seg1_mdd_pct"],
    }
    issues = []
    for ph in (0, 1):
        prefix = "C_2step_proxy"
        drift, band = (f"{prefix}_{mode}_{ph}_base" for mode in ("drift", "band"))
        expected[f"raw_open_drift_{ph}_base"] = anchors["raw_open_seg1_mdd_pct"][ph]
        for key in (drift, band):
            expected[key] = anchors["proxy_seg1_mdd_pct"][ph]
        log = cor.loc[cor.book.eq(band)].sort_values("date")
        require(pd.Index(log.date).equals(dates), f"Corridor coverage: {band}")
        issues.append(
            check_corridor(
                paths[f"proxy_band_sleeves_{ph}"], log, books[band], anchors, ph
            )
        )
        first_trigger = log.loc[log.trigger, "date"].min()
        first_paid = log.loc[log.withheld_cents.gt(0), "date"].min()
        require(
            first_trigger == pd.Timestamp(anchors["first_proxy_band_trigger"][ph])
            and first_paid == pd.Timestamp(anchors["first_proxy_band_withholding"][ph]),
            f"First corridor events: {band}",
        )
        np.testing.assert_array_equal(
            books[drift].nav.loc[:end], books[band].nav.loc[:end]
        )
    drawdowns = pd.read_csv(paths["drawdowns"])
    full_books = check_full_drawdowns(
        books, drawdowns, cfg["evaluation"]["full_absolute_valuation_count"]
    )
    sealed_dd = drawdowns.query("window == 'seg1' and series == 'nav'").set_index(
        "book", verify_integrity=True
    )
    for name, mdd in expected.items():
        book = books[name]
        require(book.index.equals(dates), f"Calendar: {name}")
        window = book.nav.loc[slice(*acct["segment_close_windows"][0])]
        depth = 1 - window / window.cummax()
        require(
            np.isfinite(window).all()
            and depth.idxmax() == end
            and window.loc[:end].idxmax() == start,
            f"Common drawdown: {name}",
        )
        check_anchor(100 * depth.max(), mdd, name)
        require(
            abs(depth.max() - sealed_dd.loc[name, "mdd"]) < 1e-12, f"Sealed MDD: {name}"
        )

    parent = pd.read_parquet(paths["parent_5m"]).sort_values("i")
    parent_book = books["M2_liq_5000000_drift"]
    require(
        np.array_equal(pd.to_datetime(parent.date).values, dates.values),
        "Exposure reference dates",
    )
    np.testing.assert_allclose(
        parent.stock_value / parent.nav, parent_book.stock_exposure, rtol=0, atol=1e-12
    )
    detail = (
        pd.read_csv(paths["attribution"])
        .query(
            "book == 'C_2step_proxy_drift_0_base' and window == 'historical_common' and anchor == 'M2_liq_5000000_drift'"
        )
        .set_index("leg", verify_integrity=True)
    )
    ridge, h5 = detail.loc["ridge"], detail.loc["h5"]
    check_bucket_effects(ref.loc[start:end], parent_book.loc[start:end], detail)
    parts = {
        "total": ridge.extra_depth_pp,
        "ridge": ridge.extra_depth_leg_pp,
        "h5": h5.extra_depth_leg_pp,
        "ridge_rate": ridge.pnl_rate_gap_depth_pp,
        "ridge_weight": ridge.weight_gap_depth_pp,
    }
    for key, value in parts.items():
        check_anchor(value, anchors["phase0_proxy_minus_5m_parent_common_pp"][key], key)
    return {
        "native_Ridge_days": len(native),
        "historical_control_books": len(expected),
        "weekly_reference_dates": len(weekly),
        "complete_month_return_days": len(inside),
        "recomputed_band_instruction_counts": issues,
        "terminal_inclusive_drawdown_books": full_books,
    }


def main():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    paths = {name: ROOT / path for name, path in cfg["sources"].items()}
    manifests = check_manifest(cfg, paths)
    inputs, industry = check_inputs(cfg, paths)
    print(
        json.dumps(
            {
                "status": cfg["experiment"]["status"],
                "sha256": file_sha(ROOT / cfg["experiment"]["manifest"]),
                "manifests": manifests,
                "materialized_inputs": inputs,
                "industry": industry,
                "matrix": check_scenarios(cfg),
                "anchors": check_history(cfg, paths),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

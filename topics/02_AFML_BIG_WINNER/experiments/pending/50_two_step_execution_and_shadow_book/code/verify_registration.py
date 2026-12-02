"""Verify EP50 pre-execution registration manifest and F0 baseline/intraday preflight gates."""

import argparse
from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
import json
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LFS_PREFIX = b"version https://git-lfs.github.com/spec/v1\noid sha256:"

INTRADAY_REQUIRED_COLUMNS = (
    "i",
    "j",
    "date",
    "instrument",
    "call_open_px_cents",
    "call_volume_shares",
    "cont_ref_px_cents",
    "cont_ref_asof_ms",
    "cont_ref_basis",
    "early_exec_vwap_cents",
    "early_high_cents",
    "early_low_cents",
    "early_volume_shares",
    "book_level",
    "early_trades",
)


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


def verify(receipt: Path, base: Path = ROOT) -> int:
    count = 0
    for line in receipt.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, name = line.split(maxsplit=1)
        target = base / name
        if not target.exists():
            raise FileNotFoundError(f"{receipt}: missing registered file {name}")
        actual = sha256_or_lfs_oid(target)
        if actual != expected:
            raise ValueError(
                f"{receipt}: {name} checksum mismatch ({actual} != {expected})"
            )
        count += 1
    return count


@cache
def _contract():
    # Other experiments also have a module named registration_contract.
    spec = spec_from_file_location("ep50_intraday_contract", Path(__file__).with_name("registration_contract.py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def required_intraday_keys(coverage_path: Path):
    """Union the independent held/selected exports across every registered book and date."""
    import numpy as np
    import pandas as pd
    import yaml
    from numbers import Integral

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    sources = cfg["sources"]
    calendar = pd.read_parquet(ROOT / sources["frozen_calendar"], columns=["i", "date"])
    calendar = calendar.set_index("i", verify_integrity=True).date.astype(str)
    symbols = pd.read_csv(ROOT / sources["frozen_symbols"]).set_index("j", verify_integrity=True).instrument
    universe = pd.read_parquet(ROOT / sources["ep48_universe"],
                               columns=["entry_idx", "instrument", "ami_ok"])
    symbol_ids = pd.Series(symbols.index, index=symbols.values)
    universe["j"] = universe.instrument.map(symbol_ids)
    if universe.j.isna().any() or not symbol_ids.index.is_unique:
        raise ValueError("Frozen universe and security IDs disagree")
    candidates = universe.groupby("entry_idx").j.agg(set).to_dict()
    liquid_counts = universe.groupby("entry_idx").ami_ok.sum().to_dict()
    symbol_names = symbols.to_dict()
    if len(calendar) != cfg["clock"]["continuous_expected_sessions"] or not calendar.is_unique:
        raise ValueError("Invalid registered trading calendar")
    grid = {}
    for tier in cfg["L1_I"]["tiers_CNY"]:
        name = cfg["L1_I"]["predesignated_primary_challenger_by_tier"][tier].removesuffix("_I2step")
        for phase in cfg["L1_I"]["schedules"][name]["all_phases"]:
            for seg, (first, last) in enumerate(cfg["clock"]["csi300_segments"], 1):
                idx = calendar.index[calendar.between(first, last)]
                if len(idx) != cfg["clock"]["segment_expected_sessions"][seg - 1]:
                    raise ValueError("Invalid registered segment")
                grid[tier, phase, seg] = set(idx)
        grid[tier, cfg["L1_I"]["primary_phase_index"], 0] = set(calendar.index)

    frame = pd.read_parquet(coverage_path, columns=[
        "capital", "phase", "segment", "i", "date", "held_j", "selected_j"
    ])
    if frame.empty or frame.duplicated(["capital", "phase", "segment", "i"]).any():
        raise ValueError("Empty or duplicate account-session coverage")
    for field in ("capital", "phase", "segment", "i"):
        if not pd.api.types.is_integer_dtype(frame[field]) or frame[field].isna().any():
            raise ValueError(f"Invalid coverage key {field}")
    days = pd.to_datetime(frame.date, errors="raise")
    if not days.eq(days.dt.normalize()).all():
        raise ValueError("Invalid coverage date")
    frame["date"] = days.dt.strftime("%Y-%m-%d")
    groups = frame.groupby(["capital", "phase", "segment"])
    if set(groups.groups) != set(grid):
        raise ValueError("Missing or unexpected tier, phase or segment in coverage")
    needs = {}
    for book, days in groups:
        if set(days.i) != grid[book]:
            raise ValueError(f"Incomplete session coverage for {book}")
        book_has_selections = False
        capital, phase, _ = book
        name = cfg["L1_I"]["predesignated_primary_challenger_by_tier"][capital].removesuffix("_I2step")
        schedule = cfg["L1_I"]["schedules"][name]
        first, last = min(grid[book]), max(grid[book])
        for row in days.itertuples(index=False):
            day = calendar.at[row.i]
            if row.date != day:
                raise ValueError("Coverage date does not match the registered trading session")
            for names in (row.held_j, row.selected_j):
                if not isinstance(names, (list, tuple, np.ndarray)):
                    raise ValueError("Holdings and selections require explicit lists")
                for j in names:
                    if isinstance(j, bool) or not isinstance(j, Integral) or j not in symbol_names:
                        raise ValueError(f"Unknown frozen security index {j}")
                    needs[row.i, int(j)] = (day, symbol_names[j])
            selected = set(row.selected_j)
            pool = candidates.get(row.i, set())
            if not selected.issubset(pool):
                raise ValueError("Selection outside the frozen universe for this entry session")
            if pool and not schedule["enable_sub"]:
                for leg, available in (("ridge", len(pool)), ("h5_liq", liquid_counts[row.i])):
                    leg_spec = schedule[leg]
                    active = _contract().active_sleeve_for_session(
                        row.i, first, last, hold_sessions=leg_spec["hold_sessions"],
                        sleeves=leg_spec["sleeves"], phase_offset=phase % leg_spec["rotation_stride"]
                    )
                    if active is not None and len(selected) < min(available, leg_spec["seats_K"]):
                        raise ValueError(f"Missing scheduled {leg} selections in {book} on {day}")
            book_has_selections |= bool(len(row.selected_j))
        if not book_has_selections:
            raise ValueError(f"No selections recorded for {book}")
    return needs


def verify_intraday_source_table(parquet_path: Path, required_keys) -> dict[str, int]:
    """Verify identity, clock, quote and trade coverage against an independent replay export."""
    import pandas as pd
    import pyarrow.parquet as pq

    if not required_keys:
        raise ValueError("A nonempty independent coverage set is required")
    with parquet_path.open("rb") as src:
        if src.read(4) != b"PAR1":
            raise ValueError(f"Materialized parquet required: {parquet_path}")
    table = pq.ParquetFile(parquet_path)
    absent = set(INTRADAY_REQUIRED_COLUMNS) - set(table.schema_arrow.names)
    if absent:
        raise ValueError(f"Missing intraday columns: {sorted(absent)}")
    seen = set()
    stats = {"rows": 0, "zero_call_auction_rows": 0, "zero_early_continuous_rows": 0}
    for batch in table.iter_batches(batch_size=256, columns=list(INTRADAY_REQUIRED_COLUMNS)):
        frame = batch.to_pandas()
        for col in ("i", "j"):
            if not pd.api.types.is_integer_dtype(frame[col]) or frame[col].isna().any():
                raise ValueError(f"Invalid source key {col}")
        frame = frame.set_index(["i", "j"])
        keys = list(frame.index)
        if not frame.index.is_unique or any(k in seen for k in keys):
            raise ValueError("Duplicate intraday stock-day")
        seen.update(keys)
        keep = [k in required_keys for k in keys]
        if any(keep):
            counts = _verify_intraday_batch(frame.loc[keep], required_keys)
            for k, count in counts.items():
                stats[k] += count
    if stats["rows"] != len(required_keys):
        missing = next(k for k in required_keys if k not in seen)
        raise ValueError(f"Missing {len(required_keys) - stats['rows']} required stock-days, first {missing}")
    return stats


def _verify_intraday_batch(frame, required_keys):
    import numpy as np
    import pandas as pd

    contract = _contract()
    day = pd.to_datetime(frame.date, errors="raise")
    if not day.eq(day.dt.normalize()).all():
        raise ValueError("Intraday date must identify a trading day")
    identities = zip(day.dt.strftime("%Y-%m-%d"), frame.instrument)
    if any(actual != required_keys[key] for key, actual in zip(frame.index, identities)):
        raise ValueError("Stock-day does not match frozen date or instrument")
    if frame.book_level.isna().any() or not frame.book_level.eq("L1_tick").all():
        raise ValueError("Minute aggregates are diagnostic only")
    if frame.cont_ref_asof_ms.isna().any() or not frame.cont_ref_asof_ms.eq(contract.BUY_ARRIVAL_MS).all() or not frame.cont_ref_basis.isin(
        ["best_ask", "best_bid", "last_trade", "previous_close"]
    ).all():
        raise ValueError("Missing arrival-time reference quote or basis")

    def numbers(col, *, optional=False):
        series = frame[col]
        if pd.api.types.is_bool_dtype(series) or not (
            pd.api.types.is_numeric_dtype(series) or (optional and series.isna().all())
        ):
            raise ValueError(f"Invalid numeric type in {col}")
        a = series.to_numpy(dtype=float, na_value=np.nan)
        valid = np.isfinite(a) & (a >= 0) & (a == np.floor(a))
        if optional:
            valid |= np.isnan(a)
        if not valid.all():
            raise ValueError(f"Invalid stock-day value in {col}")
        return a

    call_volume = numbers("call_volume_shares")
    early_volume = numbers("early_volume_shares")
    if (numbers("cont_ref_px_cents") <= 0).any():
        raise ValueError("A positive arrival-time reference is required")
    for price, volume in (("call_open_px_cents", call_volume),
                          ("early_low_cents", early_volume), ("early_high_cents", early_volume),
                          ("early_exec_vwap_cents", early_volume)):
        px = numbers(price, optional=True)
        if not (np.where(volume > 0, px > 0, np.isnan(px) | (px == 0))).all():
            raise ValueError(f"Price and volume disagree in {price}")

    for row in frame.itertuples():
        size = amount = high = 0
        low = None
        for _, px, q in contract.early_prints(row.early_trades):
            size += q
            amount += px * q
            high = max(high, px)
            low = px if low is None else min(low, px)
        if size != row.early_volume_shares:
            raise ValueError(f"Trade tape volume mismatch at {row.Index}")
        if size and (low, high, (2 * amount + size) // (2 * size)) != (
            row.early_low_cents, row.early_high_cents, row.early_exec_vwap_cents
        ):
            raise ValueError(f"Trade tape price mismatch at {row.Index}")
    return {"rows": len(frame), "zero_call_auction_rows": int((call_volume == 0).sum()),
            "zero_early_continuous_rows": int((early_volume == 0).sum())}


def verify_baseline_replay(replay_results: Path) -> None:
    """Check F0.1 replayed M2_liq books against sealed EP48 order and daily ledgers."""
    import numpy as np
    import pandas as pd
    import yaml

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    ep48_delivery = (ROOT / cfg["sources"]["ep48_delivery"]).resolve()
    ep48_root = ep48_delivery.parent
    verify(ep48_delivery, ep48_root)
    expected_results = ep48_root / "results"
    if expected_results.resolve() == replay_results.resolve():
        raise ValueError("Pass the independent EP50 replay results directory")

    gate = cfg["F0"]["ep48_m2_liq_parity_gate"]
    for capital in gate["tiers_CNY"]:
        for segment, days in enumerate(cfg["clock"]["segment_expected_sessions"], 1):
            book = Path("books", "M2_liq", str(capital), str(segment))
            replay = replay_results / book
            ref = expected_results / book
            status = json.loads((replay / "status.json").read_text())
            if (
                status["arm"],
                status["capital"],
                status["segment"],
                status["status"],
                status["days"],
                status["expected"],
            ) != ("M2_liq", capital, segment, "complete", days, days):
                raise ValueError(f"{book}: incomplete baseline replay")
            daily_cols = [
                "nav",
                "cash",
                "receivable",
                "stock_value",
                "fee",
                "plan",
                "matched",
                "unpriced",
            ]
            daily = pd.read_parquet(replay / "daily.parquet").set_index(["i", "date"]).sort_index()[daily_cols]
            expected = pd.read_parquet(ref / "daily.parquet").set_index(["i", "date"]).sort_index()[daily_cols]
            pd.testing.assert_index_equal(daily.index, expected.index)
            if (
                len(daily) != days
                or not daily.index.is_unique
                or not np.isfinite(daily.to_numpy(dtype=float, na_value=np.nan)).all()
                or not np.isfinite(expected.to_numpy(dtype=float, na_value=np.nan)).all()
                or daily.unpriced.ne(0).any()
                or (
                    (daily - expected).abs()
                    >= gate["daily_money_abs_error_strictly_below_CNY"]
                )
                .any()
                .any()
            ):
                raise ValueError(f"{book}: daily ledger exceeds monetary tolerance")
            order_cols = [
                "price",
                "external",
                "plan",
                "tradable",
                "after_cash",
                "matched",
                "off_plan_signed",
                "commission",
                "transfer",
                "stamp",
            ]
            orders = pd.read_parquet(replay / "orders.parquet").set_index(["i", "j"]).sort_index()[order_cols]
            sealed = pd.read_parquet(ref / "orders.parquet").set_index(["i", "j"]).sort_index()[order_cols]
            pd.testing.assert_index_equal(orders.index, sealed.index)
            if not orders.index.is_unique or not all(
                np.isfinite(f.to_numpy(dtype=float, na_value=np.nan)).all() for f in (orders, sealed)
            ):
                raise ValueError(f"{book}: invalid or duplicate order records")
            np.testing.assert_array_equal(orders.external, sealed.external)
            np.testing.assert_allclose(
                orders,
                sealed,
                rtol=0,
                atol=gate["order_amount_abs_tolerance_CNY"],
                err_msg=str(book),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--replay-results", type=Path, help="EP50 F0 results containing books/M2_liq"
    )
    parser.add_argument(
        "--intraday-parquet", type=Path, help="Optional F0.2 intraday source parquet"
    )
    parser.add_argument("--coverage-parquet", type=Path,
                        help="Independent all-phase daily holdings and selections for F0.2")
    args = parser.parse_args()
    if (args.intraday_parquet is None) != (args.coverage_parquet is None):
        parser.error("blocked_missing_intraday_source: --intraday-parquet and --coverage-parquet are required together")
    total = verify(ROOT / "registration.sha256")
    print(f"EP50 V1: {total} verified entries")
    if args.replay_results is not None:
        verify_baseline_replay(args.replay_results)
        print("EP50 F0.1: six baseline books reconciled")
    if args.intraday_parquet is not None:
        try:
            keys = required_intraday_keys(args.coverage_parquet)
            stats = verify_intraday_source_table(args.intraday_parquet, keys)
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.exit(1, f"EP50 F0.2: blocked_missing_intraday_source ({error})\n")
        print(f"EP50 F0.2: intraday source verified ({stats})")

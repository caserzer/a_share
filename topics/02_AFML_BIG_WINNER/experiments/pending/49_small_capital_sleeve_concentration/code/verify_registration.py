"""Verify EP49 pre-execution registration manifest without requiring materialized LFS binaries."""

import argparse
import json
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


def verify_baseline_replay(replay_results: Path) -> None:
    """Check the six replayed books against the sealed EP48 order and daily ledgers."""
    import numpy as np
    import pandas as pd
    import yaml

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    parent = (ROOT / cfg["sources"]["ep48_delivery"]).resolve().parent
    verify(parent / "delivery.sha256", parent)
    expected_results = parent / "results"
    if expected_results.resolve() == replay_results.resolve():
        raise ValueError("Pass the independent EP49 replay results directory")

    def read_ledger(path, keys, values):
        with path.open("rb") as src:
            if src.read(4) != b"PAR1":
                raise ValueError(f"Materialized parquet required: {path}")
        frame = pd.read_parquet(path, columns=[*keys, *values])
        if frame.isna().any().any() or not np.isfinite(frame[values]).all().all():
            raise ValueError(f"Missing or nonfinite ledger entries: {path}")
        for key in keys:
            if key == "date":
                dates = pd.to_datetime(frame[key], errors="raise")
                if not dates.eq(dates.dt.normalize()).all():
                    raise ValueError(
                        f"Expected a trading date without an intraday time: {path}"
                    )
                frame[key] = dates.dt.strftime("%Y-%m-%d")
            else:
                ids = pd.to_numeric(frame[key], errors="raise")
                if not np.isfinite(ids).all() or not ids.eq(np.floor(ids)).all():
                    raise ValueError(f"Expected integer {key}: {path}")
                frame[key] = ids.astype("int64")
        return frame.set_index(keys, verify_integrity=True).sort_index()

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
            daily_values = [
                "nav",
                "cash",
                "receivable",
                "stock_value",
                "fee",
                "plan",
                "matched",
                "unpriced",
            ]
            keys = ["i", "date"]
            daily = read_ledger(replay / "daily.parquet", keys, daily_values)
            expected = read_ledger(ref / "daily.parquet", keys, daily_values)
            pd.testing.assert_index_equal(daily.index, expected.index)
            if (
                len(daily) != days
                or daily.unpriced.ne(0).any()
                or daily.plan.sum() <= 0
            ):
                raise ValueError(f"{book}: missing dates or undefined fill rate")
            if (
                (
                    (daily - expected).abs()
                    >= gate["daily_money_abs_error_strictly_below_CNY"]
                )
                .any()
                .any()
            ):
                raise ValueError(f"{book}: daily ledger exceeds monetary tolerance")
            np.testing.assert_allclose(
                daily.fee.sum(),
                expected.fee.sum(),
                rtol=0,
                atol=gate["segment_fee_abs_tolerance_CNY"],
            )
            np.testing.assert_allclose(
                daily.matched.sum() / daily.plan.sum(),
                expected.matched.sum() / expected.plan.sum(),
                rtol=0,
                atol=gate["segment_fill_rate_abs_tolerance"],
            )
            values = [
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
            orders = read_ledger(replay / "orders.parquet", ["i", "j"], values)
            sealed = read_ledger(ref / "orders.parquet", ["i", "j"], values)
            pd.testing.assert_index_equal(orders.index, sealed.index)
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
        "--replay-results", type=Path, help="EP49 F0 results containing books/M2_liq"
    )
    args = parser.parse_args()
    total = verify(ROOT / "registration.sha256")
    print(f"EP49 V1: {total} verified entries")
    if args.replay_results is not None:
        verify_baseline_replay(args.replay_results)
        print("EP49 F0: six baseline books reconciled")

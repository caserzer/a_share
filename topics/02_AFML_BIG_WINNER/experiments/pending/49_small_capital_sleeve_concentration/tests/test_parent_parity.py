import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import yaml


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "ep49_parity", ROOT / "code/verify_registration.py"
)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class TestParentParity(unittest.TestCase):
    def test_registered_capacity_anchors_match_sealed_accounts(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
        accounts = pd.read_csv(ROOT / cfg["sources"]["ep48_accounts_csv"])
        anchors = cfg["motivation"]["prior_sealed_ep48_evidence"]
        for name, capital, arm in [
            ("m2_liq_20m", 20_000_000, "M2_liq"),
            ("m2_liq_5m", 5_000_000, "M2_liq"),
            ("m2_liq_2m", 2_000_000, "M2_liq"),
            ("b_2m", 2_000_000, "B"),
        ]:
            rows = accounts[
                (accounts.arm == arm) & (accounts.capital == capital)
            ].sort_values("segment")
            self.assertEqual(rows.segment.tolist(), [1, 2])
            for field, column in [
                ("fill_rates", "total"),
                ("mean_cash", "mean_cash"),
                ("min_comm_rate", "min_rate"),
            ]:
                self.assertEqual(anchors[name][field], rows[column].round(6).tolist())

    def test_gate_checks_net_shares_per_security(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = root / "parent"
            book = Path("books/M2_liq/2000000/1")
            replay = root / "replay"
            receipt = parent / "delivery.sha256"
            cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
            cfg["sources"]["ep48_delivery"] = str(receipt)
            cfg["F0"]["ep48_m2_liq_parity_gate"]["tiers_CNY"] = [2000000]
            cfg["clock"]["segment_expected_sessions"] = [1]
            (root / "config.yaml").write_text(yaml.safe_dump(cfg))
            daily = pd.DataFrame(
                [
                    dict(
                        i=1,
                        date="2021-01-11",
                        nav=2000000.0,
                        cash=1996990.0,
                        receivable=0.0,
                        stock_value=3010.0,
                        fee=10.0,
                        plan=3000.0,
                        matched=3000.0,
                        unpriced=0,
                    )
                ]
            )
            orders = pd.DataFrame(
                [
                    dict(
                        i=1,
                        j=j,
                        price=10.0,
                        external=qty,
                        plan=10.0 * qty,
                        tradable=10.0 * qty,
                        after_cash=10.0 * qty,
                        matched=10.0 * qty,
                        off_plan_signed=0.0,
                        commission=5.0,
                        transfer=0.0,
                        stamp=0.0,
                    )
                    for j, qty in [(1, 100), (2, 200)]
                ]
            )
            for results in [parent / "results", replay]:
                path = results / book
                path.mkdir(parents=True)
                ledger = (
                    daily.assign(date=pd.to_datetime(daily.date))
                    if results == replay
                    else daily
                )
                ledger.to_parquet(path / "daily.parquet", index=False)
                orders.to_parquet(path / "orders.parquet", index=False)
                status = dict(
                    arm="M2_liq",
                    capital=2000000,
                    segment=1,
                    status="complete",
                    days=1,
                    expected=1,
                )
                (path / "status.json").write_text(json.dumps(status))
            receipt.write_text(
                "".join(
                    f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(parent)}\n"
                    for p in sorted((parent / "results" / book).iterdir())
                )
            )
            with patch.object(verifier, "ROOT", root):
                verifier.verify_baseline_replay(replay)
                orders["external"] = [200, 100]
                orders.to_parquet(replay / book / "orders.parquet", index=False)
                with self.assertRaises(AssertionError):
                    verifier.verify_baseline_replay(replay)


if __name__ == "__main__":
    unittest.main()

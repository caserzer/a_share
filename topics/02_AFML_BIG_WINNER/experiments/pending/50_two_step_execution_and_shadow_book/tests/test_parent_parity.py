"""Cross-experiment anchor parity tests against sealed EP48, EP48 follow-up, and EP49 outputs."""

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
    "ep50_parity", ROOT / "code/verify_registration.py"
)
assert spec is not None and spec.loader is not None
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class TestEP50UpstreamParity(unittest.TestCase):
    def test_motivation_anchors_match_sealed_ep48_and_ep49_tables(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        ev = cfg["motivation"]["prior_sealed_evidence"]

        # 1. Verify EP48 M2_liq anchors across 200W, 500W, 2000W
        ep48_acc = pd.read_csv(ROOT / cfg["sources"]["ep48_accounts_csv"])
        ep48_risk = pd.read_csv(ROOT / cfg["sources"]["ep48_risk_csv"])
        for key, cap in [
            ("ep48_m2_liq_20m", 20_000_000),
            ("ep48_m2_liq_5m", 5_000_000),
            ("ep48_m2_liq_2m", 2_000_000),
        ]:
            rows = ep48_acc[
                (ep48_acc.arm == "M2_liq") & (ep48_acc.capital == cap)
            ].sort_values("segment")
            self.assertEqual(rows.segment.tolist(), [1, 2])
            self.assertEqual(ev[key]["fill_rates"], rows["total"].round(6).tolist())
            self.assertEqual(ev[key]["mean_cash"], rows["mean_cash"].round(6).tolist())
            self.assertEqual(ev[key]["min_comm_rate"], rows["min_rate"].round(6).tolist())
            r_seg = ep48_risk[
                (ep48_risk.arm == "M2_liq")
                & (ep48_risk.capital == cap)
                & (ep48_risk.segment.astype(str).isin(["1", "2"]))
            ].sort_values("segment")
            self.assertEqual(ev[key]["beta"], r_seg["beta"].round(6).tolist())
            r_all = ep48_risk[
                (ep48_risk.arm == "M2_liq")
                & (ep48_risk.capital == cap)
                & (ep48_risk.segment == "all")
            ]["active_IR"].iloc[0]
            self.assertAlmostEqual(ev[key]["active_ir_all"], float(r_all), places=6)

        # 2. Verify EP49 ablation & verdict anchors
        ep49_acc = pd.read_csv(ROOT / cfg["sources"]["ep49_accounts_csv"])
        ep49_risk = pd.read_csv(ROOT / cfg["sources"]["ep49_risk_csv"])
        ep49_verdicts = {
            row["arm"]: row
            for row in json.loads((ROOT / cfg["sources"]["ep49_verdicts_json"]).read_text())
        }
        for key, cap, arm in [
            ("ep49_c5_raw_5m_phase0", 5_000_000, "C5_raw"),
            ("ep49_c5_full_5m_phase0", 5_000_000, "C5_full"),
            ("ep49_c2_sub_2m_phase0", 2_000_000, "C2_sub"),
            ("ep49_c2_full_2m_phase0", 2_000_000, "C2_full"),
        ]:
            sub = ep49_acc.query(
                "capital == @cap and arm == @arm and phase == 0 and variant == 'base' and segment in [1, 2]"
            ).sort_values("segment")
            self.assertEqual(ev[key]["fill_rates"], sub.fill.round(6).tolist())
            self.assertEqual(ev[key]["mean_cash"], sub.mean_cash.round(6).tolist())
            self.assertEqual(ev[key]["min_comm_rate"], sub.min_rate.round(6).tolist())
            self.assertEqual(ev[key]["beta"], sub.beta.round(6).tolist())
            ir_all = ep49_risk.query(
                "capital == @cap and arm == @arm and phase == 0 and variant == 'base' and segment == -1"
            )["active_IR"].iloc[0]
            self.assertAlmostEqual(ev[key]["active_ir_all"], float(ir_all), places=6)
        self.assertEqual(
            ev["ep49_c5_full_5m_phase0"]["verdict"], ep49_verdicts["C5_full"]["verdict"]
        )
        self.assertEqual(
            ev["ep49_c2_full_2m_phase0"]["verdict"], ep49_verdicts["C2_full"]["verdict"]
        )

        # 3. Verify EP48 follow-up 20M continuous account anchors
        ep48f_acc = pd.read_csv(ROOT / cfg["sources"]["ep48_followup_accounts_csv"]).set_index("arm")
        ep48f_paired = pd.read_csv(ROOT / cfg["sources"]["ep48_followup_paired_csv"])
        c20 = ev["ep48f_continuous_20m"]
        self.assertAlmostEqual(
            c20["m2_liq_band_active_ir"], float(ep48f_acc.loc["M2_liq_band", "active_IR"]), places=6
        )
        self.assertAlmostEqual(
            c20["m2_liq_drift_active_ir"], float(ep48f_acc.loc["M2_liq_drift", "active_IR"]), places=6
        )
        self.assertAlmostEqual(
            c20["m2_liq_annual_active_ir"], float(ep48f_acc.loc["M2_liq_annual", "active_IR"]), places=6
        )
        band_drift_bp = ep48f_paired.query(
            "comparison == 'M2_liq_band minus M2_liq_drift' and stage == 'all'"
        )["bp"].iloc[0]
        self.assertAlmostEqual(c20["band_minus_drift_68m_bp"], float(band_drift_bp), places=6)

    def test_substitution_attribution_from_sealed_sleeve_equity(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
        anchor = cfg["motivation"]["prior_sealed_evidence"]["ep49_c5_sub_minus_raw_5m_phase0"]
        results = (ROOT / cfg["sources"]["ep49_accounts_csv"]).parent
        months = pd.read_csv(results / "months.csv").query("capital == 5000000 and phase == 0 and variant == 'base'")
        contributions = {}
        for arm in ("C5_raw", "C5_sub"):
            segments = []
            for segment in (1, 2):
                book = results / "arms" / arm / "5000000/base/0" / str(segment)
                daily = pd.read_parquet(book / "daily.parquet").set_index("i").iloc[:-1]
                sleeves = pd.read_parquet(book / "sleeves.parquet")
                sleeves["leg"] = sleeves.phase.lt(5).map({True: "ridge", False: "h5"})
                sleeves["nav"] = sleeves[["cash", "earmark", "receivable", "stock_value"]].sum(axis=1)
                nav = sleeves.groupby(["i", "leg"]).nav.sum().unstack().reindex(daily.index)
                self.assertLess((nav.sum(axis=1) - daily.nav).abs().max(), 0.005)
                ref = months.query("arm == @arm and segment == @segment").set_index("month")
                calendar = daily.date.str[:7]
                start = daily.nav.shift().groupby(calendar).first().loc[ref.index]
                part = nav.diff().groupby(calendar).sum().loc[ref.index].div(start, axis=0)
                self.assertLess((part.sum(axis=1) - ref.net).abs().max(), 1e-12)
                segments.append(part)
            contributions[arm] = pd.concat(segments)
        delta = contributions["C5_sub"] - contributions["C5_raw"]
        self.assertEqual(len(delta), anchor["paired_months"])
        self.assertEqual((delta.mean() * 10000).round(6).to_dict(), anchor["mean_monthly_contribution_bp"])

    def test_baseline_replay_parity_gate_detects_share_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = root / "parent"
            book = Path("books/M2_liq/2000000/1")
            replay = root / "replay"
            receipt = parent / "delivery.sha256"
            cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
            cfg["sources"]["ep48_delivery"] = str(receipt)
            cfg["F0"]["ep48_m2_liq_parity_gate"]["tiers_CNY"] = [2000000]
            cfg["clock"]["segment_expected_sessions"] = [1]
            (root / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")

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
                daily.to_parquet(path / "daily.parquet", index=False)
                orders.to_parquet(path / "orders.parquet", index=False)
                (path / "status.json").write_text(
                    json.dumps(
                        dict(
                            arm="M2_liq",
                            capital=2000000,
                            segment=1,
                            status="complete",
                            days=1,
                            expected=1,
                        )
                    ),
                    encoding="utf-8",
                )
            receipt.write_text(
                "".join(
                    f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(parent)}\n"
                    for p in sorted((parent / "results" / book).iterdir())
                ),
                encoding="utf-8",
            )
            with patch.object(verifier, "ROOT", root):
                verifier.verify_baseline_replay(replay)
                for col, invalid in [("nav", float("nan")), ("cash", float("inf"))]:
                    with self.subTest(col=col):
                        daily.assign(**{col: invalid}).to_parquet(replay / book / "daily.parquet", index=False)
                        with self.assertRaises(ValueError):
                            verifier.verify_baseline_replay(replay)
                daily.to_parquet(replay / book / "daily.parquet", index=False)
                orders["external"] = [200, 100]
                orders.to_parquet(replay / book / "orders.parquet", index=False)
                with self.assertRaises(AssertionError):
                    verifier.verify_baseline_replay(replay)


if __name__ == "__main__":
    unittest.main()

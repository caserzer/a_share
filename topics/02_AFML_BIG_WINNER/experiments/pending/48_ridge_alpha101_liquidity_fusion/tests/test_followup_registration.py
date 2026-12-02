"""Contract tests for EP48 Follow-up Revision 1 registration (self-contained without private mounts)."""

from pathlib import Path
import sys
import unittest
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
from followup_contract import (
    CorridorTransferState,
    classify_macro_quadrant,
    count_disjoint_windows,
    decompose_daily_active_return,
    verify_reconstructed_positions,
    evaluate_corridor_close,
    factor_jaccard_turnover,
    ood_guarded_score,
    regime_switch_sessions,
    release_earmark_at_rotation,
    withhold_and_split_tranche,
)
from verify_followup import verify_manifest


class TestEP48FollowupRegistration(unittest.TestCase):
    def test_manifests_and_config_sources(self):
        self.assertEqual(verify_manifest(ROOT / "registration.sha256", ROOT), 46)
        self.assertEqual(
            verify_manifest(ROOT / "execution_r2/delivery.sha256", ROOT / "execution_r2"),
            582,
        )
        followup_count = verify_manifest(
            ROOT / "revisions/followup/1/registration.sha256", ROOT
        )
        self.assertGreaterEqual(followup_count, 30)

        cfg = yaml.safe_load(
            (ROOT / "revisions/followup/1/config.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(cfg["experiment"]["id"], "EP48")
        self.assertEqual(cfg["experiment"]["series"], "followup")
        self.assertEqual(cfg["experiment"]["revision"], 1)
        self.assertEqual(cfg["experiment"]["status"], "registered_pending_execution")
        for key, rel in cfg["sources"].items():
            self.assertTrue((ROOT / rel).exists(), f"missing source {key}: {rel}")

    def attribution_inputs(self):
        # Market-only returns with five identifiable style ranks in two sectors.
        n = 16
        rng = np.random.default_rng(48)
        ranks = np.column_stack(
            [(rng.permutation(n) + 0.5) / n - 0.5 for _ in range(5)]
        )
        beta = 1 + ranks[:, 0]
        benchmark = np.full(n, 1 / n)
        portfolio = np.zeros(n)
        portfolio[np.argmax(beta)] = 1
        returns = beta * 0.01
        return dict(
            gross_portfolio_return=portfolio @ returns,
            static_custody_return=portfolio @ returns,
            intraday_trade_contribution=0.0,
            fee_rate_of_prev_nav=0.0,
            benchmark_return=0.01,
            portfolio_weights_prev=portfolio,
            benchmark_weights_prev=benchmark,
            security_returns=returns,
            security_betas_prev=beta,
            sectors_prev=np.array(["Financials"] * 8 + ["TMT"] * 8),
            style_ranks_prev=ranks,
            regression_weights_prev=np.ones(n),
        )

    def test_pure_beta_has_no_style_or_selection(self):
        res = decompose_daily_active_return(**self.attribution_inputs())
        self.assertGreater(res.beta_departure, 0)
        self.assertAlmostEqual(res.beta_departure, res.total_active, places=12)
        self.assertAlmostEqual(res.idiosyncratic_selection, 0.0, places=12)
        self.assertAlmostEqual(res.within_sector_style, 0.0, places=12)
        np.testing.assert_allclose(
            list(res.sector_contributions.values()), 0, atol=1e-12
        )

    def test_separates_nonzero_sector_style_and_selection(self):
        book = self.attribution_inputs()
        ranks = book["style_ranks_prev"]
        financials = book["sectors_prev"] == "Financials"
        sector_mean = np.where(financials, 0.003, -0.003)
        style = 0.02 * ranks[:, 1].copy()
        for rows in (financials, ~financials):
            style[rows] -= style[rows].mean()
        # Make a stock-specific gain with zero industry means and no style exposure.
        design = np.column_stack([financials, ~financials, ranks])
        shock = book["portfolio_weights_prev"] * 0.004
        fitted, *_ = np.linalg.lstsq(design, shock, rcond=None)
        residual = shock - design @ fitted
        held = np.argmax(book["portfolio_weights_prev"])
        returns = book["security_returns"] + sector_mean + style + residual
        book.update(
            security_returns=returns,
            gross_portfolio_return=returns[held],
            static_custody_return=returns[held],
        )
        res = decompose_daily_active_return(**book)
        self.assertAlmostEqual(
            sum(res.sector_contributions.values()), sector_mean[held]
        )
        self.assertAlmostEqual(res.within_sector_style, style[held])
        self.assertAlmostEqual(res.idiosyncratic_selection, residual[held])
        self.assertGreater(res.idiosyncratic_selection, 0)

    def test_partial_index_holding_has_zero_sector_tilt_and_separate_ledger_items(self):
        book = self.attribution_inputs()
        returns = book["security_returns"].copy()
        returns[:8] += 0.02
        returns[8:] -= 0.01
        portfolio = 0.5 * book["benchmark_weights_prev"]
        custody = portfolio @ returns + 0.0003
        book.update(
            portfolio_weights_prev=portfolio,
            security_returns=returns,
            static_custody_return=custody,
            intraday_trade_contribution=-0.0004,
            gross_portfolio_return=custody - 0.0004,
            fee_rate_of_prev_nav=0.0002,
        )
        # A benchmark constituent outside the signal pool still enters the benchmark.
        book["regression_weights_prev"][0] = 0
        res = decompose_daily_active_return(**book)
        np.testing.assert_allclose(
            list(res.sector_contributions.values()), 0, atol=1e-12
        )
        self.assertAlmostEqual(res.cash_drag, -0.005)
        self.assertAlmostEqual(res.benchmark_replication, 0.0025)
        self.assertAlmostEqual(res.custody_valuation, 0.0003)
        self.assertAlmostEqual(res.intraday_rebalance, -0.0004)
        self.assertAlmostEqual(res.realized_fee_drag, -0.0002)
        self.assertAlmostEqual(res.closure_error, 0)
        book["intraday_trade_contribution"] = 0.0
        with self.assertRaisesRegex(ValueError, "does not reconcile"):
            decompose_daily_active_return(**book)

    def test_uncovered_stock_keeps_its_active_weight(self):
        book = self.attribution_inputs()
        held = np.argmax(book["portfolio_weights_prev"])
        book["style_ranks_prev"][held, 1] = np.nan
        res = decompose_daily_active_return(**book)
        self.assertAlmostEqual(
            res.uncovered, (1 - 1 / 16) * book["security_returns"][held]
        )
        self.assertAlmostEqual(res.closure_error, 0)
        book["security_returns"][held] = np.nan
        with self.assertRaisesRegex(ValueError, "Missing return"):
            decompose_daily_active_return(**book)

    def test_holdings_reconcile_per_phase_security_and_separate_pending(self):
        pos = np.array([[10, 0], [5, 0]])
        pending = np.array([[0, 2], [0, 0]])
        verify_reconstructed_positions(pos, pending, pos, pending, 2)
        # Moving one share across sleeves or across custody statuses preserves totals.
        for wrong_pos, wrong_pending in [
            (np.array([[9, 0], [6, 0]]), pending),
            (np.array([[10, 2], [5, 0]]), np.zeros_like(pending)),
        ]:
            with self.assertRaisesRegex(ValueError, "differ from replay"):
                verify_reconstructed_positions(
                    wrong_pos, wrong_pending, pos, pending, 2
                )
        with self.assertRaisesRegex(ValueError, "security count"):
            verify_reconstructed_positions(pos, pending, pos, pending, 15)

    def test_leg_layout_and_separate_clearing_capitals(self):
        cfg = yaml.safe_load((ROOT / "revisions/followup/1/config.yaml").read_text())
        f0 = cfg["F0_DATA"]
        maps = f0["F0_2_holdings_and_leg_reconstruction"]["legs_by_arm"]
        for arm in ("M2", "M2_liq"):
            self.assertEqual(
                maps[arm], {"ridge": list(range(10)), "h5": list(range(10, 15))}
            )
        self.assertEqual(maps["A"], {"ridge": list(range(10))})
        for arm in ("H5_T10", "H5_liq_T10", "H5_liq_strict_top10_cash"):
            self.assertEqual(maps[arm], {"h5": list(range(5))})
        self.assertEqual(
            f0["F0_3_standalone_filtered_h5_experiment"][
                "separate_clearing_controls_CNY"
            ],
            {"A": 14_000_000, "H5_T10": 6_000_000, "H5_liq_T10": 6_000_000},
        )

    def test_macro_quadrant_boundaries(self):
        self.assertEqual(classify_macro_quadrant(0.042, 0.88), "Q2_Bull_LowAct")
        self.assertEqual(classify_macro_quadrant(0.0, 1.0), "Q2_Bull_LowAct")
        self.assertEqual(classify_macro_quadrant(0.001, 1.001), "Q1_Bull_HighAct")
        self.assertEqual(classify_macro_quadrant(-0.05, 1.25), "Q3_Bear_HighAct")
        self.assertEqual(classify_macro_quadrant(-0.02, 0.90), "Q4_Bear_LowAct")
        self.assertEqual(classify_macro_quadrant(float("nan"), 1.1), "UNKNOWN")

    def test_disjoint_windows_jaccard_and_ood_shrinkage(self):
        self.assertEqual(count_disjoint_windows([0, 1, 2, 5, 6, 10, 14, 15], horizon=5), 4)
        f1 = {f"alpha_{i}" for i in range(10)}
        f2 = {f"alpha_{i}" for i in range(5, 15)}
        # Intersection = 5, union = 15 -> turnover = 1 - 5/15 = 2/3
        self.assertAlmostEqual(factor_jaccard_turnover(f1, f2), 2.0 / 3.0, places=12)

        knn = np.array([0.20, -0.10, 0.40])
        static = np.array([0.00, 0.10, 0.20])
        out_normal, flag_normal = ood_guarded_score(
            knn, static, mean_neighbor_distance=2.40, prequarter_q90_distance=2.40
        )
        self.assertFalse(flag_normal)
        np.testing.assert_allclose(out_normal, knn)

        out_ood, flag_ood = ood_guarded_score(
            knn, static, mean_neighbor_distance=2.75, prequarter_q90_distance=2.40
        )
        self.assertTrue(flag_ood)
        np.testing.assert_allclose(out_ood, np.array([0.10, 0.00, 0.30]))
        for distance, threshold in [(np.nan, 2.4), (2.7, np.nan), (np.inf, 2.4)]:
            missing_score, flag = ood_guarded_score(
                knn, static, mean_neighbor_distance=distance, prequarter_q90_distance=threshold
            )
            self.assertIsNone(flag)
            np.testing.assert_array_equal(missing_score, static)

    def test_switches_are_directional_truncated_and_clustered(self):
        states = ["Q1", "Q2", "Q1", "Q2", "UNKNOWN", "Q1", "Q2"] + ["Q2"] * 22 + ["Q1"]
        rows = regime_switch_sessions(states)
        self.assertEqual(len(rows), len({r.session for r in rows}))
        self.assertEqual(
            [(r.session, r.origin, r.destination, r.lag) for r in rows[:4]],
            [(1, "Q1", "Q2", 1), (2, "Q2", "Q1", 1), (3, "Q1", "Q2", 1), (6, "Q1", "Q2", 1)],
        )
        event = [r for r in rows if r.event_start == 6]
        self.assertEqual([r.lag for r in event], list(range(1, 21)))
        self.assertEqual({r.cluster_start for r in rows[:-1]}, {1})
        self.assertEqual(rows[-1].cluster_start, rows[-1].event_start)
        self.assertEqual(regime_switch_sessions(["Q1", "UNKNOWN", "Q2"]), [])

    def test_continuous_corridor_transfer_clock_and_zero_nav_jump(self):
        init = CorridorTransferState()
        # Total = 25,000,000 CNY = 2,500,000,000 cents; Ridge = 76% -> 1,900,000,000 cents
        total_cents = 2_500_000_000
        ridge_cents = int(round(0.76 * total_cents))
        h5_cents = total_cents - ridge_cents
        st1 = evaluate_corridor_close(init, ridge_cents, h5_cents)
        self.assertEqual(st1.direction, "ridge_to_h5")
        self.assertEqual(st1.remaining_cents, 150_000_000)  # 1,500,000 CNY

        # Repeated breach while instruction is outstanding must NOT stack another 1.375M CNY.
        st_repeat = evaluate_corridor_close(
            st1, int(round(0.755 * total_cents)), int(round(0.245 * total_cents))
        )
        self.assertEqual(st_repeat.remaining_cents, 150_000_000)

        # Active expiring Ridge sleeve has 600,000.03 CNY = 60,000,003 cents available.
        st1, available_before_credit = release_earmark_at_rotation(st1, "h5", 0)
        self.assertEqual(available_before_credit, 0)
        st2, withheld, tranche = withhold_and_split_tranche(st1, 60_000_003)
        self.assertEqual(withheld, 60_000_003)
        self.assertEqual(sum(tranche), withheld)  # Zero cent loss across 5 H5 sleeves
        self.assertEqual(tranche, (12_000_001, 12_000_001, 12_000_001, 12_000_000, 12_000_000))
        self.assertEqual(st2.remaining_cents, 150_000_000 - 60_000_003)
        self.assertEqual(
            ridge_cents - withheld + h5_cents + sum(st2.h5_earmarked_cents),
            total_cents,
        )

        # Once natural market drift brings Ridge share to 0.695 <= 0.70, unsent balance cancels.
        st_cleared = evaluate_corridor_close(
            st2, int(round(0.695 * total_cents)), int(round(0.305 * total_cents))
        )
        self.assertIsNone(st_cleared.direction)
        self.assertEqual(st_cleared.remaining_cents, 0)
        self.assertEqual(st_cleared.h5_earmarked_cents, tranche)

        # Reverse before any H5 earmarks have been made spendable.
        reverse = evaluate_corridor_close(st2, 1_600_000_000, 900_000_000)
        self.assertEqual(reverse.direction, "h5_to_ridge")
        self.assertEqual(reverse.remaining_cents, 150_000_000)
        reverse, sent, new_tranche = withhold_and_split_tranche(reverse, 150_000_007)
        self.assertIsNone(reverse.direction)
        self.assertEqual(sum(new_tranche), sent)
        self.assertEqual(reverse.h5_earmarked_cents, tranche)
        self.assertEqual(sum(reverse.ridge_earmarked_cents), 150_000_000)
        total_reserved = sum(tranche) + sent
        redeemed = 0
        for leg, n in (("ridge", 10), ("h5", 5)):
            for phase in range(n):
                reverse, paid = release_earmark_at_rotation(reverse, leg, phase)
                redeemed += paid
                reverse, repeat = release_earmark_at_rotation(reverse, leg, phase)
                self.assertEqual(repeat, 0)
                self.assertEqual(redeemed + sum(reverse.ridge_earmarked_cents)
                                 + sum(reverse.h5_earmarked_cents), total_reserved)
        self.assertEqual(redeemed, total_reserved)

    def test_cut_only_is_identical_until_scheduled_boundary(self):
        init = CorridorTransferState()
        self.assertEqual(evaluate_corridor_close(init, 80_000, 20_000, trigger="monitor"), init)
        self.assertEqual(evaluate_corridor_close(init, 72_000, 28_000), init)
        instruction = evaluate_corridor_close(init, 72_000, 28_000, trigger="scheduled")
        self.assertEqual(instruction.remaining_cents, 2_000)
        self.assertEqual(instruction.direction, "ridge_to_h5")
        self.assertEqual(evaluate_corridor_close(instruction, 71_000, 29_000, trigger="monitor"),
                         instruction)
        cfg = yaml.safe_load((ROOT / "revisions/followup/1/config.yaml").read_text())
        r12 = cfg["R1_REGIME"]["R1_2_continuous_regime_transition_books"]
        self.assertIn("M2_liq_cont_cut_only", r12["arms"])
        self.assertEqual(r12["expected_ledger_days"], r12["expected_ordinary_closes"] + 1)
        self.assertEqual(r12["expected_ordinary_closes"], r12["expected_paired_daily_returns"] + 1)
        self.assertEqual((r12["expected_ledger_days"], r12["expected_paired_daily_returns"]), (1391, 1389))


if __name__ == "__main__":
    unittest.main()

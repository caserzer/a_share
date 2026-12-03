"""Deterministic contract and boundary tests for EP50 Follow-up V1 registration."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
import pandas as pd
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load_local_module(alias: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(alias, ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fc = _load_local_module("ep50_followup_contract", "code/followup50_contract.py")
vf = _load_local_module("ep50_followup_verifier", "code/verify_followup.py")
v1c = _load_local_module("ep50_v1_contract", "code/registration_contract.py")


class TestEP50FollowupRegistration(unittest.TestCase):
    def test_manifests_and_config_contract(self):
        self.assertEqual(vf.verify_manifest(ROOT / "registration.sha256", ROOT), 38)
        self.assertGreaterEqual(
            vf.verify_manifest(
                ROOT / "execution_r1/delivery.sha256", ROOT / "execution_r1"
            ),
            1000,
        )
        fu_count = vf.verify_manifest(
            ROOT / "revisions/followup/1/registration.sha256", ROOT
        )
        self.assertGreaterEqual(fu_count, 30)

        cfg = yaml.safe_load(
            (ROOT / "revisions/followup/1/config.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(vf.verify_followup_registration(cfg), fu_count)
        self.assertEqual(cfg["experiment"]["id"], "EP50")
        self.assertEqual(
            cfg["L1_C"]["primary_book_count"], len(cfg["L1_C"]["clocks"]) * 2 * 2
        )
        self.assertEqual(cfg["M1_TIMING"]["nextopen_diagnostic"]["continuous_books"], 4)
        self.assertEqual(cfg["M2_BAND_DRIFT"]["parents"]["phases"], [0])
        self.assertEqual(cfg["S1"]["additional_book_count"], 8)
        self.assertEqual(cfg["decision"]["mdd_role"], "mandatory_disclosure")
        self.assertEqual(
            cfg["decision"]["live_execution_status"],
            "blocked_missing_intraday_execution_evidence",
        )
        self.assertEqual(cfg["experiment"]["series"], "followup")
        self.assertEqual(cfg["experiment"]["revision"], 1)
        self.assertEqual(cfg["experiment"]["status"], "registered_pending_execution")
        self.assertEqual(
            cfg["governance_and_scope"]["tier_disposition"][2000000]["status"],
            "outside_followup_scope",
        )
        self.assertEqual(
            cfg["governance_and_scope"]["tier_disposition"][5000000]["status"],
            "active_target_tier",
        )
        self.assertFalse(
            cfg["governance_and_scope"]["evaluation_horizon_policy"][
                "independent_segment_restarts_in_primary"
            ]
        )
        self.assertEqual(
            cfg["clock"]["continuous_expected_sessions"],
            fc.CONTINUOUS_EXPECTED_SESSIONS,
        )
        self.assertEqual(cfg["clock"]["complete_months"], fc.CONTINUOUS_COMPLETE_MONTHS)
        self.assertEqual(cfg["L1_C"]["predesignated_primary_clock"], "C_2step_proxy")
        self.assertEqual(
            cfg["L1_C"]["prefunded_open_reference_clock"], "C_2step_strict"
        )
        self.assertEqual(
            tuple(cfg["governance_and_scope"]["rebalance_experimental_factors"]),
            fc.REBALANCE_MODES,
        )

        signed = {
            line.split(maxsplit=1)[1]
            for line in (ROOT / "revisions/followup/1/registration.sha256")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        }
        for key, rel in cfg["sources"].items():
            self.assertTrue((ROOT / rel).exists(), f"missing source {key}: {rel}")
            self.assertIn(rel, signed, f"unsigned source {key}: {rel}")

    def test_band_touches_both_endpoints_and_allocates_locked_cash_by_sleeve(self):
        cfg = vf.read_config()
        c = _load_local_module(
            "ep48_registered_corridor", cfg["sources"]["ep48f_corridor_contract"]
        )
        band = cfg["L1_C"]["rebalance_modes"]["band"]
        self.assertEqual(
            (band["lower_trigger_le"], band["upper_trigger_ge"]), (0.65, 0.75)
        )
        initial = c.CorridorTransferState(None)
        self.assertEqual(
            c.evaluate_corridor_close(initial, 65, 35).direction, "h5_to_ridge"
        )
        self.assertIsNone(c.evaluate_corridor_close(initial, 66, 34).direction)
        high = c.evaluate_corridor_close(initial, 7500, 2500)
        self.assertEqual(high.direction, "ridge_to_h5")
        state, sent, allocation = c.withhold_and_split_tranche(high, 12)
        self.assertEqual((sent, allocation), (12, (3, 3, 2, 2, 2)))
        state = c.evaluate_corridor_close(state, 7000, 3000)
        self.assertIsNone(state.direction)
        self.assertEqual(sum(state.h5_earmarked_cents), 12)

    def test_daily_close_limit_lock_asymmetry(self):
        # Closed at statutory up-limit: cannot buy, CAN sell!
        self.assertEqual(
            fc.can_trade_daily_close(
                session_tradable=True,
                close_cents=1100,
                up_limit_cents=1100,
                down_limit_cents=900,
            ),
            (False, True),
        )
        # Closed at statutory down-limit: CAN buy, cannot sell!
        self.assertEqual(
            fc.can_trade_daily_close(
                session_tradable=True,
                close_cents=900,
                up_limit_cents=1100,
                down_limit_cents=900,
            ),
            (True, False),
        )
        # Suspended session: neither buy nor sell!
        self.assertEqual(
            fc.can_trade_daily_close(
                session_tradable=False,
                close_cents=1000,
                up_limit_cents=1100,
                down_limit_cents=900,
            ),
            (False, False),
        )
        # One cent inside limits: both tradable.
        self.assertEqual(
            fc.can_trade_daily_close(
                session_tradable=True,
                close_cents=1099,
                up_limit_cents=1100,
                down_limit_cents=900,
            ),
            (True, True),
        )

    def test_proxy_vs_strict_close_two_step_execution_and_no_cross_netting(self):
        # Sleeve 0 holds 1,000 shares of stock 0 due at session 10 (prev close 100.00, closes at 98.00, down_limit 90.00).
        # Sleeve 0 rotates into stock 1 (prev close 20.00, opens at 20.00, rallies +7% intraday to close at 21.40, up_limit 22.00).
        common_kwargs = dict(
            session_idx=10,
            opening_cash_cents=(1_000_000,),
            claims_cents=(0,),
            opening_holdings={(0, 0): 1000},
            pending_holdings={},
            due_sessions={(0, 0): 10},
            signal_sell_obligations={(0, 0): 1000},
            rotations=[
                fc.SleeveRotationChoice(
                    sleeve=0,
                    hold_sessions=5,
                    seats_k=1,
                    selected_securities=(1,),
                )
            ],
            prev_close_cents={0: 10000, 1: 2000},
            open_cents={0: 9900, 1: 2000},
            close_cents={0: 9800, 1: 2140},
            up_limit_cents={0: 11000, 1: 2200},
            down_limit_cents={0: 9000, 1: 1800},
            session_tradable={0: True, 1: True},
            star_mask={0: False, 1: False},
            instrument_code={0: "SH600000", 1: "SH600036"},
            trade_date="2025-05-06",
        )

        strict_res = fc.settle_daily_close_two_step(
            mode="C_2step_strict", **common_kwargs
        )
        proxy_res = fc.settle_daily_close_two_step(
            mode="C_2step_proxy", **common_kwargs
        )

        # Both arms sell all 1,000 expiring shares of stock 0 at 98.00 CNY and confirm identical cash.
        self.assertEqual(strict_res.sell_result.external_sold_shares[0], 1000)
        self.assertEqual(proxy_res.sell_result.external_sold_shares[0], 1000)
        self.assertEqual(
            strict_res.sell_result.confirmed_cash_cents,
            proxy_res.sell_result.confirmed_cash_cents,
        )

        # C_2step_strict caps buy at 20.00 * 1.05 = 21.00 CNY -> rejects 21.40 CNY close without overdraft!
        self.assertEqual(strict_res.frozen_buys.orders[0].buy_limit_cents, 2100)
        self.assertEqual(strict_res.buy_result.external_bought_shares[1], 0)
        self.assertEqual(
            strict_res.ending_cash_cents, strict_res.sell_result.confirmed_cash_cents
        )

        # C_2step_proxy reserves min(22.00, round(21.40 * 1.01)) = 21.61 CNY, fills at 21.40 CNY, releases 0.21 CNY/sh pad!
        self.assertEqual(proxy_res.frozen_buys.orders[0].buy_limit_cents, 2161)
        bought_qty = proxy_res.buy_result.external_bought_shares[1]
        self.assertGreater(bought_qty, 0)
        self.assertGreater(proxy_res.buy_result.fees_cents[1], 0)
        self.assertGreater(proxy_res.ending_cash_cents[0], 0)
        self.assertEqual(proxy_res.updated_due_sessions[(0, 1)], 15)
        self.assertGreater(v1c.two_step_fill_ratio(proxy_res.fill_audit_rows), 0.95)
        self.assertLess(v1c.two_step_fill_ratio(strict_res.fill_audit_rows), 0.60)

        # Today's sale outcome must never change an order already frozen at the open.
        locked = fc.settle_daily_close_two_step(
            mode="C_2step_strict",
            **(common_kwargs | {"close_cents": {0: 9000, 1: 2000}}),
        )
        self.assertEqual(locked.frozen_buys, strict_res.frozen_buys)
        self.assertEqual(locked.sell_result.external_sold_shares[0], 0)
        self.assertGreater(locked.buy_result.external_bought_shares[1], 0)
        no_cash = common_kwargs | {
            "opening_cash_cents": (0,),
            "close_cents": {0: 9800, 1: 2000},
        }
        frozen_empty = fc.settle_daily_close_two_step(mode="C_2step_strict", **no_cash)
        self.assertEqual(frozen_empty.frozen_buys.orders, ())
        self.assertGreater(frozen_empty.frozen_buys.planned_buy_shares[1], 0)
        self.assertGreater(frozen_empty.ending_cash_cents[0], 0)
        self.assertGreater(
            fc.settle_daily_close_two_step(
                mode="C_2step_proxy", **no_cash
            ).buy_result.external_bought_shares[1],
            0,
        )

        # Verify zero cross-step netting when Sleeve 0 sells stock 0 due and Sleeve 1 buys stock 0 at close!
        two_sleeve = fc.settle_daily_close_two_step(
            session_idx=10,
            mode="C_2step_proxy",
            opening_cash_cents=(10_000, 10_000_000),
            claims_cents=(0, 0),
            opening_holdings={(0, 0): 1000},
            pending_holdings={},
            due_sessions={(0, 0): 10},
            signal_sell_obligations={(0, 0): 1000},
            rotations=[
                fc.SleeveRotationChoice(
                    sleeve=1, hold_sessions=5, seats_k=1, selected_securities=(0,)
                )
            ],
            prev_close_cents={0: 10000},
            open_cents={0: 9900},
            close_cents={0: 9800},
            up_limit_cents={0: 11000},
            down_limit_cents={0: 9000},
            session_tradable={0: True},
            star_mask={0: False},
            instrument_code={0: "SH600000"},
            trade_date="2025-05-06",
        )
        # Step 1 sells 1000 shares externally with full sell fee + stamp duty; Step 2 buys externally with full buy fee!
        self.assertEqual(two_sleeve.sell_result.external_sold_shares[0], 1000)
        self.assertGreater(two_sleeve.sell_result.fees_cents[0], 0)
        self.assertGreater(two_sleeve.buy_result.external_bought_shares[0], 0)
        self.assertGreater(two_sleeve.buy_result.fees_cents[0], 0)
        self.assertEqual(len(two_sleeve.fill_audit_rows), 2)

    def test_four_stage_timing_ladder_exact_closure(self):
        rng = np.random.default_rng(50)
        months = pd.period_range("2021-02", "2026-09", freq="M")
        d_close = pd.Series(rng.normal(80.0, 120.0, size=68), index=months)
        strict = d_close + rng.normal(18.0, 20.0, size=68)
        proxy = strict + rng.normal(12.0, 15.0, size=68)
        r_close = proxy + rng.normal(-2.0, 5.0, size=68)
        r_open = r_close + rng.normal(8.0, 25.0, size=68)

        dec = fc.decompose_timing_ladder_bp(
            raw_open_bp=r_open,
            raw_close_bp=r_close,
            c_2step_proxy_bp=proxy,
            c_2step_strict_bp=strict,
            d_close_bp=d_close,
        )
        self.assertLess(dec.closure_error_bp, 1e-10)
        np.testing.assert_allclose(
            dec.strict_minus_d_close_bp
            + dec.proxy_minus_strict_bp
            + dec.raw_close_minus_proxy_bp
            + dec.raw_open_minus_raw_close_bp,
            r_open - d_close,
            rtol=0,
            atol=1e-10,
        )

        inputs = dict(
            raw_open_bp=r_open,
            raw_close_bp=r_close,
            c_2step_proxy_bp=proxy,
            c_2step_strict_bp=strict,
            d_close_bp=d_close,
        )
        for bad in (
            d_close.iloc[:-1],
            d_close.iloc[::-1],
            pd.concat([d_close.iloc[:-1], d_close.iloc[[-2]]]),
        ):
            with self.assertRaisesRegex(ValueError, "68 calendar months"):
                fc.decompose_timing_ladder_bp(**(inputs | {"d_close_bp": bad}))

    def test_continuous_5m_verdict_gates(self):
        passing = dict(
            rebalance_mode="band",
            parent_5m_continuous_ok=True,
            self_financing_ok=True,
            strict_accounting_ok=True,
            phase_fill_rates={0: 0.941, 1: 0.936},
            phase_mean_cash={0: 0.062, 1: 0.064},
            phase_min_comm_rates={0: 0.051, 1: 0.052},
            phase_active_irs={0: 1.480, 1: 1.441},
            phase_realized_betas={0: 0.820, 1: 0.827},
            paired_68m_mean_vs_5m_m2_liq_bp=25.0,
            same_mode_5m_m2_liq_active_ir=1.349,
            paired_68m_mean_vs_20m_bp=18.0,
            ci95_lower_68m_vs_20m_bp=-5.0,
            same_mode_20m_realized_beta=0.8346,
        )
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(**passing), "pass_daily_proxy_gates"
        )
        for overrides in (
            {"primary_phase": 1},
            {"phase_fill_rates": {0: 0.95, 1: np.nan}},
            {"phase_mean_cash": {0: 0.06}},
        ):
            self.assertEqual(
                fc.evaluate_continuous_5m_verdict(**(passing | overrides)),
                "unevaluable_incomplete_metrics",
            )
        beta_edge = passing | {
            "same_mode_20m_realized_beta": 0.83,
            "phase_realized_betas": {0: 0.93, 1: 0.73},
        }
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(**beta_edge), "pass_daily_proxy_gates"
        )
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(
                **(passing | {"strict_accounting_ok": False})
            ),
            "fail_accounting_or_self_financing",
        )
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(
                **(passing | {"phase_fill_rates": {0: 0.941, 1: 0.895}})
            ),
            "fail_fill_rate_gate",
        )
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(
                **(passing | {"phase_mean_cash": {0: 0.062, 1: 0.105}})
            ),
            "fail_cash_or_commission_friction_gate",
        )
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(
                **(passing | {"phase_active_irs": {0: 1.340, 1: 1.441}})
            ),
            "fail_same_tier_improvement_gate",
        )
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(
                **(passing | {"ci95_lower_68m_vs_20m_bp": -30.0})
            ),
            "fail_20m_fidelity_gate",
        )
        self.assertEqual(
            fc.evaluate_continuous_5m_verdict(
                **(passing | {"phase_realized_betas": {0: 0.820, 1: 0.720}})
            ),
            "fail_20m_fidelity_gate",
        )

    def two_seat_inputs(self):
        return dict(
            session_idx=10,
            trade_date="2025-05-06",
            opening_cash_cents=(2_000_000,),
            claims_cents=(0,),
            opening_holdings={},
            pending_holdings={},
            due_sessions={},
            signal_sell_obligations={},
            rotations=[fc.SleeveRotationChoice(0, 5, 2, (0, 1))],
            prev_close_cents={0: 1000, 1: 1000},
            open_cents={0: 1000, 1: 1000},
            close_cents={0: 1000, 1: 1000},
            up_limit_cents={0: 1100},
            down_limit_cents={0: 900, 1: 900},
            session_tradable={0: True, 1: True},
            star_mask={},
            instrument_code={0: "SH600000", 1: "SH600036"},
        )

    def test_unquotable_plan_stays_in_fill_denominator(self):
        kw = self.two_seat_inputs()
        for mode in ("C_2step_strict", "C_2step_proxy"):
            res = fc.settle_daily_close_two_step(mode=mode, **kw)
            rows = {row.security: row for row in res.fill_audit_rows}
            self.assertEqual(res.frozen_buys.planned_buy_shares, {0: 1000, 1: 1000})
            self.assertEqual(
                (
                    rows[1].planned_shares,
                    rows[1].reference_cents,
                    rows[1].filled_shares,
                ),
                (1000, 1000, 0),
            )
            self.assertEqual(v1c.two_step_fill_ratio(rows.values()), 0.5)
            px = "open_cents" if mode == "C_2step_strict" else "close_cents"
            with self.assertRaisesRegex(
                ValueError, "unevaluable_missing_plan_reference"
            ):
                fc.settle_daily_close_two_step(mode=mode, **(kw | {px: {0: 1000}}))

    def test_strict_odd_lot_sell_cannot_impair_frozen_buy(self):
        kw = self.two_seat_inputs()
        limit = 1050
        reserved = 100 * limit + v1c.broker_fee_cents(
            100 * limit, kw["trade_date"], buy=True
        )
        kw.update(
            opening_cash_cents=(reserved,),
            opening_holdings={(0, 0): 1},
            due_sessions={(0, 0): 10},
            signal_sell_obligations={(0, 0): 1},
            rotations=[fc.SleeveRotationChoice(0, 5, 1, (1,))],
            prev_close_cents={0: 2},
            open_cents={0: 2, 1: 1000},
            close_cents={0: 2, 1: 1000},
            up_limit_cents={0: 3, 1: 1100},
            down_limit_cents={0: 1, 1: 900},
        )
        res = fc.settle_daily_close_two_step(mode="C_2step_strict", **kw)
        self.assertEqual(res.frozen_buys.reserved_cents, (reserved,))
        self.assertEqual(res.sell_result.unsold_obligations, {(0, 0): 1})
        self.assertEqual(res.buy_result.external_bought_shares[1], 100)
        self.assertGreaterEqual(res.ending_cash_cents[0], 0)

    def test_unsold_and_newly_listed_inventory_obeys_original_plan(self):
        kw = self.two_seat_inputs()
        kw.update(
            opening_holdings={(0, 0): 1000},
            due_sessions={(0, 0): 10},
            signal_sell_obligations={(0, 0): 500},
            rotations=[],
        )
        partial = fc.settle_daily_close_two_step(mode="C_2step_strict", **kw)
        self.assertEqual(partial.ending_holdings, {(0, 0): 500})
        self.assertEqual(partial.fill_audit_rows[0].planned_shares, 500)
        kw.update(down_limit_cents={})
        blocked = fc.settle_daily_close_two_step(mode="C_2step_strict", **kw)
        self.assertEqual(blocked.sell_result.unsold_obligations, {(0, 0): 500})
        self.assertEqual(v1c.two_step_fill_ratio(blocked.fill_audit_rows), 0)
        with self.assertRaisesRegex(ValueError, "unevaluable_missing_plan_reference"):
            fc.settle_daily_close_two_step(
                mode="C_2step_strict", **(kw | {"prev_close_cents": {}})
            )

    def test_terminal_open_keeps_due_inventory_without_reading_close(self):
        kw = self.two_seat_inputs()
        kw.update(
            trade_date="2026-10-12",
            opening_holdings={(0, 0): 100},
            pending_holdings={(0, 0): 3},
            due_sessions={(0, 0): 10},
            opening_cash_cents=(100,),
            claims_cents=(200,),
            earmarked_cents=(300,),
            close_cents={},
            prev_close_cents={},
            up_limit_cents={},
            down_limit_cents={},
            session_tradable={},
        )
        for mode in ("C_2step_strict", "C_2step_proxy"):
            result = fc.settle_daily_close_two_step(mode=mode, **kw)
            self.assertEqual(result.outstanding_close_obligations, {(0, 0): 100})
            self.assertEqual(result.ending_holdings, {(0, 0): 100})
            self.assertEqual(result.ending_cash_cents, (100,))
            self.assertEqual(result.pending_holdings, {(0, 0): 3})
            self.assertEqual(
                (result.claims_cents, result.earmarked_cents), ((200,), (300,))
            )
            self.assertEqual(result.nav_cents, 103600)
            self.assertEqual(result.fill_audit_rows, ())
            self.assertEqual(result.updated_due_sessions, {(0, 0): 10})

    def test_terminal_cutoff_for_all_registered_clocks(self):
        end = fc.CONTINUOUS_SPAN[1]
        for clock in ("C_2step_proxy", "C_2step_strict", "raw_close"):
            self.assertEqual(fc.eligible_clock_actions(clock, end), ())
        self.assertEqual(fc.eligible_clock_actions("D_close", end), ("sell_open",))
        self.assertEqual(fc.eligible_clock_actions("raw_open", end), ("pooled_open",))
        self.assertEqual(
            fc.eligible_clock_actions("D_nextopen", end),
            ("settle_queued_open_buy", "sell_open"),
        )
        self.assertEqual(
            fc.eligible_clock_actions("C_2step_strict", "2026-10-09")[0],
            "freeze_open_for_close_buy",
        )

    def test_leg_contribution_removes_transfers_and_counts_profit_once(self):
        np.testing.assert_allclose(
            fc.leg_contributions([70, 30], [60, 40], [-10, 10]), [0, 0]
        )
        actual = fc.leg_contributions([70, 30], [53, 43], [-10, 10])
        np.testing.assert_allclose(actual, [-0.07, 0.03])
        self.assertAlmostEqual(actual.sum(), -0.04)
        with self.assertRaisesRegex(ValueError, "nonconserving"):
            fc.leg_contributions([70, 30], [60, 40], [-10, 0])

    def test_source_fact_keys_and_parity_cannot_accept_wrong_data(self):
        cfg = vf.read_config()
        cfg["motivation"]["sealed_ep50_r1_facts"]["ep50_5m_continuous_phase0_drift"][
            "D_close"
        ]["end_nav_CNY"] = 8266211.0
        with self.assertRaisesRegex(ValueError, "Sealed fact mismatch"):
            vf.verify_sealed_facts(cfg)
        s = pd.DataFrame(
            dict(i=[0, 1], date=["2025-02-17", "2025-02-18"], nav=[1.0, 1.0])
        )
        for changed in (
            s.assign(nav=[np.nan, 1]),
            s.assign(i=[1, 2]),
            s.assign(date=[s.date[0]] * 2),
            s.assign(nav=[1.0, 1.01]),
        ):
            with self.assertRaises(ValueError):
                vf._max_error(s, changed, ["nav"], 0.005)
        self.assertEqual(
            vf._max_error(s, s.set_index(pd.Index([3, 4])), ["nav"], 0.005), 0
        )

    def test_segment_prefix_stops_before_the_nine_winddown_dates(self):
        cfg = vf.read_config()
        settings = cfg["F0_CONT"]["F0_2_parent_5m_continuous_books"]
        seg = pd.read_parquet(ROOT / cfg["sources"]["ep49_5m_seg1_daily"])
        self.assertEqual(len(seg), 1001)
        self.assertEqual(settings["seg1_ordinary_prefix_sessions"], 991)
        control = seg.copy()
        control.loc[control.index[991:1000], "nav"] += 100
        err, tail = vf.compare_segment_to_continuous(control, seg, settings)
        self.assertEqual(err, 0)
        self.assertEqual(len(tail), 9)
        self.assertEqual([r["date"] for r in tail], settings["seg1_winddown_sessions"])
        self.assertEqual(tail[0]["nav"], 100)
        self.assertTrue(all(r["ridge_new_roll_exceeds_segment_end"] for r in tail))
        control.loc[control.index[990], "nav"] += 0.01
        with self.assertRaisesRegex(ValueError, "reconciliation error"):
            vf.compare_segment_to_continuous(control, seg, settings)

    def test_independent_sleeve_reconstruction_and_terminal_open_mark(self):
        market = SimpleNamespace(
            symbols=["A"],
            cl=np.array([[100.0], [800.0]]),
            op=np.array([[90.0], [110.0]]),
        )
        initial = [1000.0] * 15
        evcols = (
            "i event_no sleeve j kind quantity price_CNY fee_CNY amount_CNY".split()
        )
        events = pd.DataFrame(
            [
                (0, 0, 0, 0, "trade", 2, 100, 1, 0),
                (0, 1, 0, -1, "transfer_out", 0, 0, 0, 50),
                (0, 2, 10, -1, "earmark_in", 0, 0, 0, 50),
                (1, 0, 0, 0, "share_entitlement", 1, 0, 0, 0),
                (1, 1, 0, 0, "dividend_entitlement", 0, 0, 0, 2),
                (1, 2, 10, -1, "release", 0, 0, 0, 50),
            ],
            columns=evcols,
        )
        positions = pd.DataFrame(
            [[0, 0, 0, 2, 0], [1, 0, 0, 2, 1]],
            columns="i sleeve j shares pending".split(),
        )
        rows = []
        for i in (0, 1):
            for p in range(15):
                cash = 749 if p == 0 else 1050 if i == 1 and p == 10 else 1000
                rows.append(
                    (
                        i,
                        p,
                        cash,
                        50 if p == 10 and i == 0 else 0,
                        2 if p == 0 and i == 1 else 0,
                        ([200, 330][i] if p == 0 else 0),
                    )
                )
        sleeves = pd.DataFrame(
            rows, columns="i sleeve cash earmarked receivable stock_value".split()
        )
        daily = pd.DataFrame(
            [
                [0, 14999, 14799, 200, 0, 9949, 50, 1, 200, 0],
                [1, 15131, 14799, 330, 2, 10081, 0, 0, 0, 0],
            ],
            columns="i nav cash stock_value receivable ridge_nav earmarked fee buy sell".split(),
        )
        args = dict(
            daily=daily,
            sleeves=sleeves,
            positions=positions,
            events=events,
            market=market,
            initial_cash=initial,
            tolerance=0.005,
        )
        self.assertEqual(vf.verify_custody(**args), 0.0)
        for override in (
            {"sleeves": sleeves.iloc[1:]},
            {"positions": positions.assign(sleeve=1)},
            {"events": events.iloc[1:]},
            {"events": events.assign(kind="unknown")},
            {"daily": daily.assign(nav=daily.nav + 0.01)},
        ):
            with self.assertRaises(ValueError):
                vf.verify_custody(**(args | override))


if __name__ == "__main__":
    unittest.main()

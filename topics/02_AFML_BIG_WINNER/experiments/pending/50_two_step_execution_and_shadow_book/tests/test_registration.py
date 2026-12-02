"""Deterministic contract and boundary tests for EP50 V1 pre-execution registration."""

import importlib.util
import hashlib
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load_local_module(alias: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(alias, ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


c = _load_local_module("ep50_contract", "code/registration_contract.py")
v = _load_local_module("ep50_verifier", "code/verify_registration.py")


class TestEP50RegistrationContract(unittest.TestCase):
    def test_manifest_and_config_contract(self):
        count = v.verify(ROOT / "registration.sha256")
        self.assertGreaterEqual(count, 25)
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["experiment"]["id"], "EP50")
        self.assertEqual(cfg["experiment"]["revision"], 1)
        self.assertEqual(cfg["experiment"]["status"], "registered_pending_execution")
        self.assertEqual(
            cfg["L1_I"]["predesignated_primary_challenger_by_tier"],
            {2000000: "C2_sub_I2step", 5000000: "C5_scaled_nosub_I2step"},
        )
        self.assertFalse(cfg["L1_I"]["topup_enabled"])
        for key, rel in cfg["sources"].items():
            self.assertTrue((ROOT / rel).exists(), f"missing source {key}: {rel}")
        signed = {line.split(maxsplit=1)[1] for line in (ROOT / "registration.sha256").read_text().splitlines()}
        self.assertTrue(set(cfg["sources"].values()).issubset(signed))
        self.assertEqual(cfg["F0"]["intraday_source_gate"]["required_columns"], list(v.INTRADAY_REQUIRED_COLUMNS))
        self.assertEqual(cfg["L1_I"]["step2_continuous_auction_buy"]["arrival_ms_from_0930"], c.BUY_ARRIVAL_MS)
        self.assertIn("D_close_minus_D_close_no_reuse", cfg["M1"]["M1_1_limit_and_cash_bridge"]["single_clock_contrasts"])
        self.assertEqual(cfg["P2"]["governance_isolation"]["registration_date_floor"],
                         cfg["experiment"]["registered_on"])

    def test_scaled_vs_legacy_h5_keep_bound(self):
        # At K=10, N=300, scaled == legacy == 45.
        self.assertEqual(c.h5_keep_bound(300, 10, mode="scaled"), 45)
        self.assertEqual(c.h5_keep_bound(300, 10, mode="legacy_15pct"), 45)
        # At K=6 (C5), scaled tightens to 27 (4.5x K), while legacy stays 45 (7.5x K).
        self.assertEqual(c.h5_keep_bound(300, 6, mode="scaled"), 27)
        self.assertEqual(c.h5_keep_bound(300, 6, mode="legacy_15pct"), 45)
        # At K=5 (C5_k12_5_sub for 200W), scaled tightens to 23; Ridge K=12 keep_bound is 17.
        self.assertEqual(c.h5_keep_bound(300, 5, mode="scaled"), 23)
        self.assertEqual(c.ridge_keep_bound(300, 12), 17)
        self.assertEqual(c.ridge_keep_bound(300, 15), 21)

    def test_dated_exchange_continuous_price_cages(self):
        # Post-2023-04-10 Main Board: max(ref * 1.02, ref + 10 cents), capped at up_limit.
        # 5.00 CNY (500 cents): +2% is 510 cents, +10 cents is 510 cents; at 4.00 CNY (400): +2%=408 < 410!
        self.assertEqual(
            c.continuous_buy_cage_limit_cents(
                400, 440, instrument_code="SH600000", trade_date="2024-06-03"
            ),
            410,
        )
        self.assertEqual(
            c.continuous_buy_cage_limit_cents(
                5000, 5500, instrument_code="SH600000", trade_date="2024-06-03"
            ),
            5100,
        )
        # Pre-2023-04-10 Main Board had no continuous 2% cage -> up_limit_cents.
        self.assertEqual(
            c.continuous_buy_cage_limit_cents(
                5000, 5500, instrument_code="SH600000", trade_date="2022-06-03"
            ),
            5500,
        )
        # ChiNext and Main share the ten-tick provision from the switch date.
        self.assertEqual(
            c.continuous_buy_cage_limit_cents(
                400, 480, instrument_code="SZ300308", trade_date="2024-06-03"
            ),
            410,
        )
        for symbol, on, expected in [
            ("SZ300308", "2023-04-07", 408), ("SZ300308", "2023-04-10", 410),
            ("SH688256", "2024-06-03", 408), ("SZ000001", "2023-04-10", 410),
            ("689009.SH", "2024-06-03", 408), ("300308.SZ", "2024-06-03", 410),
        ]:
            with self.subTest(symbol=symbol, trade_date=on):
                self.assertEqual(c.continuous_buy_cage_limit_cents(
                    400, 480, instrument_code=symbol, trade_date=on), expected)
        self.assertEqual(
            c.continuous_buy_cage_limit_cents(
                400, 480, instrument_code="SH688256", trade_date="2022-06-03"
            ),
            408,
        )

    def test_intraday_two_step_zero_call_volume_blocks_fake_proceeds(self):
        # Sleeve 0 holds 1000 shares of stock 0 (prev close 100 CNY, down_limit 90 CNY), 0 settled cash.
        # Daily open exists (100 CNY), but 09:25 call_volume_shares == 0 -> Step 1 MUST fill 0 shares!
        step1_zero = c.settle_step1_expiring_sells(
            opening_cash_cents=(0,),
            opening_holdings={(0, 0): 1000},
            sell_obligations={(0, 0): 1000},
            sell_limit_cents={0: 9000},
            exec_price_cents={0: 0},
            can_sell={0: True},
            star_mask={0: False},
            trade_date="2025-05-06",
            market_volume_shares={0: 0},
            early_trades={0: []},
            max_participation_rate=0.10,
        )
        self.assertEqual(step1_zero.external_sold_shares[0], 0)
        self.assertEqual(step1_zero.confirmed_cash_cents, (0,))
        self.assertEqual(step1_zero.unsold_obligations, {(0, 0): 1000})

        # Step 2 attempts to buy stock 1 (50 CNY) -> gets trimmed to 0 because confirmed_cash is 0!
        frozen2 = c.freeze_step2_confirmed_cash_buys(
            confirmed_cash_cents=step1_zero.confirmed_cash_cents,
            post_sell_holdings=step1_zero.post_sell_holdings,
            seats=[c.Step2SeatTarget(sleeve=0, security=1, ideal_cents=5_000_000)],
            sizing_ref_price_cents={1: 5000},
            buy_limit_cents={1: 5100},
            star_mask={1: False},
            instrument_code={1: "SH600036"},
            trade_date="2025-05-06",
        )
        self.assertEqual(len(frozen2.orders), 0)
        self.assertEqual(frozen2.reserved_cents, (0,))

    def test_two_step_confirmed_proceeds_fund_same_day_buys_without_overdraft(self):
        # Sleeve 0 starts with 1,000 CNY cash and 1,000 shares of stock 0.
        # Step 1 sells at 96.00 CNY (gapped down 4% from 100 CNY prev close, still >= 90 CNY down_limit!).
        step1 = c.settle_step1_expiring_sells(
            opening_cash_cents=(100_000,),
            opening_holdings={(0, 0): 1000},
            sell_obligations={(0, 0): 1000},
            sell_limit_cents={0: 9000},
            exec_price_cents={0: 9600},
            can_sell={0: True},
            star_mask={0: False},
            trade_date="2025-05-06",
        )
        self.assertEqual(step1.external_sold_shares[0], 1000)
        self.assertGreater(step1.confirmed_cash_cents[0], 9_600_000)

        # L1-D D_close sizes from morning open 20.00 CNY with +5% limit (21.00 CNY) and settles at close 20.60 CNY.
        lim_buy = c.daily_close_buy_limit_cents(2000, 2200, max_premium_bps=500)
        self.assertEqual(lim_buy, 2100)
        frozen_buy = c.freeze_step2_confirmed_cash_buys(
            confirmed_cash_cents=step1.confirmed_cash_cents,
            post_sell_holdings=step1.post_sell_holdings,
            seats=[c.Step2SeatTarget(sleeve=0, security=1, ideal_cents=9_700_000)],
            sizing_ref_price_cents={1: 2000},
            buy_limit_cents={1: lim_buy},
            star_mask={1: False},
            instrument_code={1: "SH601318"},
            trade_date="2025-05-06",
        )
        self.assertLessEqual(frozen_buy.reserved_cents[0], step1.confirmed_cash_cents[0])
        settled = c.settle_step2_buys(
            frozen_buy,
            confirmed_cash_cents=step1.confirmed_cash_cents,
            post_sell_holdings=step1.post_sell_holdings,
            exec_price_cents={1: 2060},
            can_buy={1: True},
            star_mask={1: False},
        )
        self.assertGreater(settled.external_bought_shares[1], 0)
        self.assertGreaterEqual(settled.ending_cash_cents[0], 0)

        # If close surges to 21.50 CNY (> 21.00 limit), buy cleanly cancels without overdraft.
        rejected = c.settle_step2_buys(
            frozen_buy,
            confirmed_cash_cents=step1.confirmed_cash_cents,
            post_sell_holdings=step1.post_sell_holdings,
            exec_price_cents={1: 2150},
            can_buy={1: True},
            star_mask={1: False},
        )
        self.assertEqual(rejected.external_bought_shares[1], 0)
        self.assertEqual(rejected.ending_cash_cents, step1.confirmed_cash_cents)

    def test_m1_1_decoupled_sell_and_buy_limits_isolate_gap_down_sells(self):
        # Stock 0 (expiring sell 200 shares): prev close 100.00, opens at 98.00 (down_limit 90.00).
        # Stock 1 (new buy 200 shares): prev close 50.00, opens at 50.50 (up_limit 55.00).
        common = dict(
            base_demands={(0, 0): -200.0, (0, 1): 200.0},
            close_holdings={(0, 0): 200},
            settled_cash_cents=(1_200_000,),
            star_mask={},
            instrument_code={0: "SH600000", 1: "SH600036"},
            signal_date="2025-05-05",
            trade_date="2025-05-06",
        )
        open_mkt = dict(
            opening_cash_cents=(1_200_000,),
            opening_holdings={(0, 0): 200},
            open_price_cents={0: 9800, 1: 5050},
            can_buy={0: True, 1: True},
            can_sell={0: True, 1: True},
            auction_date="2025-05-06",
        )
        # 1) sealed_pclose: BOTH sell and buy get rejected!
        f_pclose = c.freeze_split_limit_orders(
            **common, buy_limit_cents={0: 10000, 1: 5000}, sell_limit_cents={0: 10000, 1: 5000}
        )
        r_pclose = c.settle_split_limit_open(f_pclose, **open_mkt)
        self.assertEqual(r_pclose.external_shares, {0: 0, 1: 0})

        # 2) sealed_sell_downlim: sell clears (-200), high-open buy remains blocked (0)!
        f_sell_dl = c.freeze_split_limit_orders(
            **common, buy_limit_cents={0: 10000, 1: 5000}, sell_limit_cents={0: 9000, 1: 4500}
        )
        r_sell_dl = c.settle_split_limit_open(f_sell_dl, **open_mkt)
        self.assertEqual(r_sell_dl.external_shares, {0: -200, 1: 0})

        # 3) sealed_both_wide: both sell (-200) and +1% gap-up buy (+200 <= +3% limit) clear!
        f_both = c.freeze_split_limit_orders(
            **common, buy_limit_cents={0: 10300, 1: 5150}, sell_limit_cents={0: 9000, 1: 4500}
        )
        r_both = c.settle_split_limit_open(f_both, **open_mkt)
        self.assertEqual(r_both.external_shares, {0: -200, 1: 200})

    def test_verdict_gate_blocks_when_intraday_source_missing_and_validates_all_gates(self):
        good_5m = dict(
            capital_cny=5_000_000,
            intraday_source_ready=True,
            baseline_replay_ok=True,
            self_financing_ok=True,
            continuous_accounting_ok=True,
            phase_fill_rates={0: (0.94, 0.93), 1: (0.93, 0.92)},
            mean_cash_segments=(0.06, 0.07),
            min_comm_rates=(0.10, 0.09),
            paired_mean_vs_same_tier_bp=25.0,
            active_ir_all=1.52,
            ep48_same_tier_active_ir=1.296201,
            paired_mean_vs_20m_bp=15.0,
            ci95_lower_vs_20m_bp=2.0,
            realized_betas=(0.83, 0.78),
        )
        self.assertEqual(c.evaluate_tier_verdict(**good_5m), "pass_engineering_viable")
        self.assertEqual(c.evaluate_tier_verdict(**{**good_5m, "baseline_replay_ok": False}),
                         "fail_parent_reconciliation")
        self.assertEqual(c.evaluate_tier_verdict(**{**good_5m, "baseline_replay_ok": None}),
                         "unevaluable_incomplete_metrics")
        self.assertEqual(
            c.evaluate_tier_verdict(**{**good_5m, "intraday_source_ready": False}),
            "blocked_missing_intraday_source",
        )
        self.assertEqual(c.evaluate_tier_verdict(**{**good_5m, "intraday_source_ready": False,
                                                    "self_financing_ok": None, "continuous_accounting_ok": None}),
                         "blocked_missing_intraday_source")
        self.assertEqual(
            c.evaluate_tier_verdict(
                **{**good_5m, "phase_fill_rates": {0: (0.94, 0.93)}}
            ),
            "unevaluable_incomplete_metrics",
        )
        self.assertEqual(
            c.evaluate_tier_verdict(
                **{**good_5m, "phase_fill_rates": {0: (0.94, 0.93), 1: (0.89, 0.92)}}
            ),
            "fail_fill_rate_gate",
        )

    def test_p2_shadow_trio_orthogonality(self):
        trio = [
            c.ShadowBookSpec(
                "S20_knn_band",
                20_000_000,
                "knn_60d_30n",
                "band_65_75_to_70",
                "amihud20_exact_top_two_thirds",
            ),
            c.ShadowBookSpec(
                "S20_staticQ_band",
                20_000_000,
                "quarter_static_top10",
                "band_65_75_to_70",
                "amihud20_exact_top_two_thirds",
            ),
            c.ShadowBookSpec(
                "S20_knn_drift",
                20_000_000,
                "knn_60d_30n",
                "natural_drift",
                "amihud20_exact_top_two_thirds",
            ),
        ]
        self.assertTrue(c.validate_shadow_trio(trio))
        with self.assertRaises(ValueError):
            c.validate_shadow_trio(
                [trio[0], c.ShadowBookSpec("S20_staticQ_band", 20_000_000, "quarter_static_top10", "natural_drift", "amihud20_exact_top_two_thirds"), trio[2]]
            )

    def test_shadow_start_requires_timely_seal_after_acceptance(self):
        zone = ZoneInfo("Asia/Shanghai")
        dates = [date(2026, 10, 13), date(2026, 12, 2), date(2026, 12, 3),
                 date(2026, 12, 4), date(2026, 12, 7)]
        hashes = dict.fromkeys(["ridge", "knn_h5", "static_h5", "universe_liquidity"], "a" * 64)
        accepted = datetime(2026, 12, 2, 20, tzinfo=zone)
        digest = hashlib.sha256((ROOT / "registration.sha256").read_bytes()).hexdigest()
        receipts = {
            dates[0]: (datetime(2026, 10, 13, 16, tzinfo=zone), hashes),
            dates[1]: (accepted, hashes),
            dates[2]: (datetime(2026, 12, 4, 9, 15, tzinfo=zone), hashes),
            dates[3]: (datetime(2026, 12, 4, 16, tzinfo=zone), hashes),
        }
        def start(timestamp, evidence):
            return c.first_prospective_signal(dates, timestamp, evidence, accepted_manifest_sha256=digest)
        self.assertIsNone(start(None, receipts))
        self.assertEqual(start(accepted, receipts), dates[3])
        self.assertIsNone(start(accepted, {dates[2]: receipts[dates[2]]}))
        with self.assertRaises(ValueError):
            start(datetime(2026, 10, 12, 9, tzinfo=zone), receipts)
        with self.assertRaises(ValueError):
            c.first_prospective_signal(dates, accepted, receipts, accepted_manifest_sha256="0" * 64)

    def test_partial_fills_follow_prints_and_shared_order_fee_reserve(self):
        cash = (1505, 500000)
        common = dict(post_sell_holdings={}, star_mask={})
        freeze = dict(seats=[c.Step2SeatTarget(0, 0, 1000), c.Step2SeatTarget(1, 0, 199000)],
                      sizing_ref_price_cents={0: 1000}, buy_limit_cents={0: 1000},
                      instrument_code={0: "SH600000"}, trade_date="2025-05-06", **common)
        tape = {0: [dict(ms=1000, price_cents=999, shares=5000),
                    dict(ms=1001, price_cents=901, shares=100),
                    dict(ms=2000, price_cents=1001, shares=9900)]}
        frozen = c.freeze_step2_confirmed_cash_buys(confirmed_cash_cents=cash, **freeze)
        self.assertEqual(frozen.orders[0].external_by_sleeve, (1, 199))
        def settle(frozen, budget, trades):
            return c.settle_step2_buys(frozen, confirmed_cash_cents=budget, can_buy={0: True},
                                       early_trades=trades, **common)
        executed = settle(frozen, cash, tape)
        self.assertEqual(executed.external_bought_shares, {0: 10})
        self.assertEqual(executed.bought_value_cents, {0: 9010})
        self.assertEqual(settle(frozen, cash, {0: []}).ending_cash_cents, cash)
        with self.assertRaises(ValueError):
            settle(frozen, cash, {})
        with self.assertRaises(ValueError):
            c.settle_step2_buys(frozen, confirmed_cash_cents=cash, can_buy={0: True},
                                exec_price_cents={0: 1000}, market_volume_shares={0: 10000}, **common)
        for budget in [cash, (1003, 500000)]:
            frozen = c.freeze_step2_confirmed_cash_buys(confirmed_cash_cents=budget, **freeze)
            for fill in [1, 50, 99, 100, 101, 199, 200]:
                paid = settle(frozen, budget, {0: [dict(ms=1001, price_cents=1000, shares=10 * fill)]})
                self.assertGreaterEqual(min(paid.ending_cash_cents), 0)
                self.assertEqual(sum(budget) - sum(paid.ending_cash_cents),
                                 sum(paid.bought_value_cents.values()) + sum(paid.fees_cents.values()))

    def test_live_remainder_then_cancel_counts_only_confirmed_cash_and_one_fee(self):
        data = dict(opening_cash_cents=(0,), opening_holdings={(0, 0): 300},
                    sell_obligations={(0, 0): 300}, sell_limit_cents={0: 900},
                    can_sell={0: True}, star_mask={}, trade_date="2025-05-06",
                    market_volume_shares={0: 1000}, exec_price_cents={0: 1000})
        tape = [dict(ms=0, price_cents=899, shares=1000),
                dict(ms=1000, price_cents=1010, shares=500),
                dict(ms=1001, price_cents=1500, shares=3000)]
        result = c.settle_step1_expiring_sells(**data, early_trades={0: tape})
        self.assertEqual((result.call_sold_shares[0], result.carry_sold_shares[0],
                          result.cancelled_shares[0]), (100, 50, 150))
        self.assertEqual(result.unsold_obligations, {(0, 0): 150})
        self.assertEqual(result.post_sell_holdings, {(0, 0): 150})
        self.assertEqual(result.fees_cents, {0: c.broker_fee_cents(150500, data["trade_date"], buy=False)})
        self.assertEqual(result.confirmed_cash_cents[0], 150500 - result.fees_cents[0])
        self.assertEqual(result.call_cash_cents[0], 100000 - c.broker_fee_cents(100000, data["trade_date"], buy=False))
        with self.assertRaises(ValueError):
            c.settle_step1_expiring_sells(**data)
        with self.assertRaises(ValueError):
            c.settle_step1_expiring_sells(**{**data, "exec_price_cents": {0: 0}}, early_trades={0: []})

    def test_original_clock_plans_survive_cash_trimming_and_opposite_sides(self):
        s = c.settle_step1_expiring_sells(
            opening_cash_cents=(0,), opening_holdings={(0, 0): 100}, sell_obligations={(0, 0): 100},
            sell_limit_cents={0: 900}, exec_price_cents={0: 1000}, can_sell={0: True},
            star_mask={}, trade_date="2025-05-06")
        budget = c.close_buy_budget((0,), s.confirmed_cash_cents, reuse_sale_proceeds=False)
        self.assertEqual(budget, (0,))
        self.assertEqual(c.close_buy_budget((0,), s.confirmed_cash_cents, reuse_sale_proceeds=True),
                         s.confirmed_cash_cents)
        self.assertEqual(c.close_buy_budget((500,), (493,), reuse_sale_proceeds=False), (493,))
        f = c.freeze_step2_confirmed_cash_buys(
            confirmed_cash_cents=budget, post_sell_holdings=s.post_sell_holdings,
            seats=[c.Step2SeatTarget(0, 0, 100000)], sizing_ref_price_cents={0: 1000},
            buy_limit_cents={0: 1050}, star_mask={}, instrument_code={0: "SH600000"},
            trade_date="2025-05-06")
        buy = c.settle_step2_buys(f, confirmed_cash_cents=s.confirmed_cash_cents,
                                  post_sell_holdings=s.post_sell_holdings, exec_price_cents={0: 1000},
                                  can_buy={0: True}, star_mask={})
        rows = c.two_step_fill_rows(1, s, f, buy, signal_close_cents={0: 1000})
        self.assertEqual([(r.clock, r.planned_shares, r.filled_shares) for r in rows],
                         [("sell", 100, 100), ("buy", 100, 0)])
        self.assertEqual(c.two_step_fill_ratio(rows), 0.5)
        self.assertEqual(buy.ending_cash_cents, s.confirmed_cash_cents)
        with self.assertRaises(ValueError):
            c.two_step_fill_ratio(rows + rows)
        with self.assertRaises(ValueError):
            c.two_step_fill_ratio([])

    def test_same_close_cash_pair_settles_actual_cash_in_both_books(self):
        params = dict(post_sell_holdings={}, seats=[c.Step2SeatTarget(0, 1, 100000)],
                      sizing_ref_price_cents={1: 1000}, buy_limit_cents={1: 1050},
                      star_mask={}, instrument_code={1: "SH600000"}, trade_date="2025-05-06")
        for reuse, expected in [(False, 0), (True, 100)]:
            budget = c.close_buy_budget((0,), (200000,), reuse_sale_proceeds=reuse)
            frozen = c.freeze_step2_confirmed_cash_buys(confirmed_cash_cents=budget, **params)
            result = c.settle_step2_buys(frozen, confirmed_cash_cents=(200000,),
                                         post_sell_holdings={}, star_mask={}, exec_price_cents={1: 1002},
                                         can_buy={1: True})
            self.assertEqual(frozen.planned_buy_shares, {1: 100})
            self.assertEqual(result.external_bought_shares.get(1, 0), expected)
            self.assertEqual(result.ending_cash_cents[0],
                             200000 - expected * 1002 - sum(result.fees_cents.values()))

    def test_intraday_input_requires_finite_prices_coverage_ticks_and_identity(self):
        keys = {(10, 1): ("2025-05-06", "SH600000")}
        row = dict(i=10, j=1, date="2025-05-06", instrument="SH600000",
                   call_open_px_cents=0, call_volume_shares=0, cont_ref_px_cents=1000,
                   cont_ref_asof_ms=1000, cont_ref_basis="best_ask",
                   early_exec_vwap_cents=1000, early_low_cents=901, early_high_cents=1001,
                   early_volume_shares=10000, book_level="L1_tick",
                   early_trades=[dict(ms=1001, price_cents=901, shares=100),
                                 dict(ms=1002, price_cents=1001, shares=9900)])
        with tempfile.TemporaryDirectory() as tmp:
            pq = Path(tmp) / "intraday.parquet"
            def check(data, required=keys):
                data.to_parquet(pq, index=False)
                return v.verify_intraday_source_table(pq, required)
            self.assertEqual(check(pd.DataFrame([row]))["zero_call_auction_rows"], 1)
            zero = dict(row, early_trades=[], early_volume_shares=0, early_exec_vwap_cents=None,
                        early_high_cents=None, early_low_cents=None, call_open_px_cents=None)
            self.assertEqual(check(pd.DataFrame([zero]))["zero_early_continuous_rows"], 1)
            for change in [dict(call_volume_shares=10, call_open_px_cents=float("nan")),
                           dict(early_exec_vwap_cents=float("nan")), dict(cont_ref_px_cents=-1),
                           dict(early_volume_shares=10001), dict(early_low_cents=999),
                           dict(book_level="1m_bar"), dict(date="2025-05-07"),
                           dict(instrument="SZ300001"), dict(cont_ref_asof_ms=1001),
                           dict(call_volume_shares=0.5), dict(early_trades=list(reversed(row["early_trades"])))]:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    check(pd.DataFrame([dict(row, **change)]))
            for frame, expected in [(pd.DataFrame([row]).iloc[:0], keys), (pd.DataFrame([row]), {}),
                                    (pd.DataFrame([row]), {(10, 2): next(iter(keys.values()))})]:
                with self.assertRaises(ValueError):
                    check(frame, expected)
            cli = subprocess.run([sys.executable, str(ROOT / "code/verify_registration.py"),
                                  "--intraday-parquet", str(pq)], capture_output=True, text=True)
            self.assertNotEqual(cli.returncode, 0)
            self.assertIn("--coverage-parquet", cli.stderr)

    def test_coverage_requires_every_registered_book_session_and_frozen_security(self):
        config = yaml.safe_load((ROOT / "config.yaml").read_text())
        dates = pd.bdate_range("2025-01-02", periods=25).strftime("%Y-%m-%d").tolist()
        config["clock"].update(continuous_expected_sessions=25, segment_expected_sessions=[13, 13],
                               csi300_segments=[[dates[0], dates[12]], [dates[12], dates[-1]]])
        config["sources"].update(frozen_calendar="days.parquet", frozen_symbols="symbols.csv",
                                 ep48_universe="universe.parquet")
        rows = []
        for capital, phases in [(2000000, range(5)), (5000000, range(2))]:
            for phase in phases:
                for segment, indices in [(1, range(13)), (2, range(12, 25)), (0, range(25))]:
                    if segment == 0 and phase:
                        continue
                    for i in indices:
                        rows.append(dict(capital=capital, phase=phase, segment=segment, i=i,
                                         date=dates[i], held_j=[2] if i else [], selected_j=[1, 3]))
        coverage = pd.DataFrame(rows)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.yaml").write_text(yaml.safe_dump(config))
            pd.DataFrame(dict(i=range(25), date=dates)).to_parquet(root / "days.parquet")
            pd.DataFrame(dict(j=[1, 2, 3], instrument=["SH600000", "SZ300001", "SH600001"])).to_csv(
                root / "symbols.csv", index=False)
            pd.DataFrame([(i, sym, True) for i in range(25) for sym in ["SH600000", "SH600001"]],
                         columns=["entry_idx", "instrument", "ami_ok"]).to_parquet(root / "universe.parquet")
            path = root / "coverage.parquet"
            with patch.object(v, "ROOT", root):
                coverage.to_parquet(path)
                needs = v.required_intraday_keys(path)
                self.assertEqual(len(needs), 74)
                self.assertEqual(needs[24, 2], (dates[-1], "SZ300001"))
                for bad in [coverage.iloc[1:], coverage[coverage.phase.ne(4)],
                            pd.concat([coverage, coverage.head(1)]),
                            coverage.assign(date=dates[0]),
                            coverage.assign(selected_j=[[1]] * len(coverage)),
                            coverage.assign(selected_j=[[2]] * len(coverage)),
                            coverage.assign(held_j=[[99]] * len(coverage))]:
                    with self.assertRaises(ValueError):
                        bad.to_parquet(path)
                        v.required_intraday_keys(path)


if __name__ == "__main__":
    unittest.main()

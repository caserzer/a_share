"""Contract and boundary tests for EP49 V1 pre-execution registration (200W & 500W CNY)."""

import importlib.util
from pathlib import Path
import unittest
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load_local_module(alias: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(alias, ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_contract = _load_local_module(
    "ep49_registration_contract", "code/registration_contract.py"
)
_verifier = _load_local_module(
    "ep49_verify_registration", "code/verify_registration.py"
)

active_sleeve_for_session = _contract.active_sleeve_for_session
audit_net_order = _contract.audit_net_order
TopupSeat = _contract.TopupSeat
freeze_close_orders = _contract.freeze_close_orders
settle_frozen_open = _contract.settle_frozen_open
evaluate_tier_verdict = _contract.evaluate_tier_verdict
select_buffered_with_affordable_sub = _contract.select_buffered_with_affordable_sub
verify = _verifier.verify


class TestEP49Registration(unittest.TestCase):
    def test_manifest_and_config_contract(self):
        count = verify(ROOT / "registration.sha256")
        self.assertGreaterEqual(count, 20)
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["experiment"]["id"], "EP49")
        self.assertEqual(cfg["experiment"]["revision"], 1)
        self.assertEqual(cfg["experiment"]["status"], "registered_pending_execution")
        self.assertEqual(
            cfg["experiment"]["target_capital_tiers_CNY"], [2000000, 5000000]
        )
        self.assertEqual(
            cfg["L1"]["predesignated_primary_challenger_by_tier"],
            {2000000: "C2_full", 5000000: "C5_full"},
        )
        for key, rel in cfg["sources"].items():
            self.assertTrue((ROOT / rel).exists(), f"missing source {key}: {rel}")

    def test_c2_and_c5_rotation_schedules_and_phases(self):
        # C2 Ridge: H=10, S=2 -> stride=5, 5 phases (0..4)
        rotations_p0 = [
            (
                i,
                active_sleeve_for_session(
                    i, 100, 130, hold_sessions=10, sleeves=2, phase_offset=0
                ),
            )
            for i in range(100, 125)
        ]
        active_p0 = [(i, p) for i, p in rotations_p0 if p is not None]
        self.assertEqual(active_p0, [(100, 0), (105, 1), (110, 0), (115, 1), (120, 0)])
        # Session 121 has 121 + 10 = 131 > 130 -> must stop opening new sleeves near segment end
        self.assertIsNone(
            active_sleeve_for_session(
                121, 100, 130, hold_sessions=10, sleeves=2, phase_offset=1
            )
        )
        # C2 H5 single sleeve (H=5, S=1, stride=5) rotates on exact same sessions as C2 Ridge!
        h5_p0 = [
            i
            for i in range(100, 125)
            if active_sleeve_for_session(
                i, 100, 130, hold_sessions=5, sleeves=1, phase_offset=0
            )
            is not None
        ]
        self.assertEqual(h5_p0, [100, 105, 110, 115, 120])

    def test_high_price_unaffordable_lot_substitution_and_incumbent_exemption(self):
        # 200W C2 Ridge sleeve: 700,000 CNY = 70,000,000 cents, K=15, w_max=2/15 -> cap = 9,333,333 cents (~93,333 CNY)
        candidates = list(range(30))
        elig = {j: True for j in candidates}
        prices = {j: 3000 for j in candidates}  # 30 CNY normal stocks
        prices[0] = (
            160_000  # 1,600 CNY stock (100 shares = 160,000 CNY > 93,333 CNY cap)
        )
        prices[1] = (
            50_000  # 500 CNY STAR stock (200 shares = 100,000 CNY > 93,333 CNY cap)
        )
        star = {j: (j == 1) for j in candidates}

        chosen, skipped = select_buffered_with_affordable_sub(
            candidates,
            held_in_sleeve=set(),
            seats_k=15,
            keep_bound=21,
            eligible_mask=elig,
            close_price_cents=prices,
            star_mask=star,
            sleeve_close_equity_cents=70_000_000,
            trade_date="2025-03-04",
            enable_sub=True,
        )
        self.assertEqual(len(chosen), 15)
        self.assertEqual(skipped, [0, 1])
        self.assertEqual(chosen, list(range(2, 17)))

        # If stock 0 is ALREADY held in sleeve and inside keep_bound, it is retained without forced sale.
        chosen_held, skipped_held = select_buffered_with_affordable_sub(
            candidates,
            held_in_sleeve={0},
            seats_k=15,
            keep_bound=21,
            eligible_mask=elig,
            close_price_cents=prices,
            star_mask=star,
            sleeve_close_equity_cents=70_000_000,
            trade_date="2025-03-04",
            enable_sub=True,
        )
        self.assertIn(0, chosen_held)
        self.assertEqual(skipped_held, [1])

    def test_prefunding_does_not_use_expected_sale_or_cancelled_sale(self):
        # A = 200 shares x CNY 100, opening settled cash CNY 10,000.
        # The base plans to sell 100 A and buy 300 B at CNY 40.
        holdings = {(0, 0): 200}
        close = {0: 10000, 1: 4000}
        args = dict(
            base_demands={(0, 0): -100, (0, 1): 300},
            close_holdings=holdings,
            settled_cash_cents=(1000000,),
            close_price_cents=close,
            star_mask={},
            instrument_code={0: "A", 1: "B"},
            signal_date="2025-03-03",
            trade_date="2025-03-04",
        )
        auction = dict(
            auction_date="2025-03-04",
            opening_cash_cents=(1000000,),
            opening_holdings=holdings,
            open_price_cents=close,
            can_buy={0: True, 1: True},
            can_sell={0: False, 1: True},
        )
        base = settle_frozen_open(freeze_close_orders(**args), **auction)
        self.assertEqual(base.external_shares, {0: 0, 1: 200})
        full = freeze_close_orders(
            **args,
            topup_seats=[
                TopupSeat(0, 0, 1, 1500000, 3000000),
                TopupSeat(0, 1, 2, 1500000, 3000000),
            ],
        )
        filled = settle_frozen_open(full, **auction)
        self.assertEqual(filled.external_shares, {0: 0, 1: 200})
        self.assertEqual(filled.cash_cents, (199492,))
        # Restoring the original 200 A shares may never fund further B orders.
        self.assertEqual(sum(full.orders[0].external), 0)

    def test_continuous_demands_cross_before_lots_and_charge_one_broker_fee(self):
        args = dict(
            base_demands={(0, 0): 60.0, (1, 0): 60.0},
            close_holdings={},
            settled_cash_cents=(100000, 100000),
            close_price_cents={0: 1000},
            star_mask={},
            instrument_code={0: "A"},
            signal_date="2025-03-03",
            trade_date="2025-03-04",
        )
        auction = dict(
            auction_date="2025-03-04",
            opening_cash_cents=args["settled_cash_cents"],
            opening_holdings={},
            open_price_cents={0: 1000},
            can_buy={0: True},
            can_sell={0: True},
        )
        fill = settle_frozen_open(freeze_close_orders(**args), **auction)
        self.assertEqual(fill.external_shares[0], 100)
        self.assertEqual(fill.fees_cents[0], 501)
        self.assertEqual(fill.cash_cents, (49749, 49750))
        # A purely internal cross of 50 has no board minimum or external fee.
        args.update(
            base_demands={(0, 0): 50.0, (1, 0): -50.0}, close_holdings={(1, 0): 100}
        )
        auction["opening_holdings"] = args["close_holdings"]
        frozen = freeze_close_orders(**args)
        self.assertEqual(frozen.orders[0].crossed, (50, -50))
        cross = settle_frozen_open(frozen, **auction)
        self.assertEqual(cross.external_shares[0], 0)
        self.assertEqual(cross.fees_cents[0], 0)
        self.assertEqual(cross.cash_cents, (50000, 150000))

    def test_star_topup_uses_broker_net_and_frozen_limit(self):
        holdings = {(0, 0): 200}
        args = dict(
            base_demands={},
            close_holdings=holdings,
            settled_cash_cents=(1500000,),
            close_price_cents={0: 10000},
            star_mask={0: True},
            instrument_code={0: "S"},
            signal_date="2025-03-03",
            trade_date="2025-03-04",
            topup_seats=[TopupSeat(0, 0, 1, 2500000, 5000000)],
        )
        frozen = freeze_close_orders(**args)
        self.assertEqual(sum(frozen.orders[0].external), 0)
        args["settled_cash_cents"] = (2100000,)
        frozen = freeze_close_orders(**args)
        self.assertEqual(sum(frozen.orders[0].external), 200)
        auction = dict(
            auction_date="2025-03-04",
            opening_cash_cents=(2100000,),
            opening_holdings=holdings,
            open_price_cents={0: 10001},
            can_buy={0: True},
            can_sell={0: True},
        )
        self.assertEqual(settle_frozen_open(frozen, **auction).external_shares, {0: 0})
        # A lower open permits the pre-submitted 200 shares only.
        auction["open_price_cents"][0] = 5000
        self.assertEqual(
            settle_frozen_open(frozen, **auction).external_shares, {0: 200}
        )
        # With a second sleeve already submitting 200 shares, a 100-share
        # top-up is pooled into one legal external purchase of 300.
        args.update(settled_cash_cents=(1500000, 2200000), base_demands={(1, 0): 200})
        frozen = freeze_close_orders(**args)
        self.assertEqual(frozen.orders[0].external, (100, 200))
        self.assertEqual(sum(frozen.reserved_cents), 3000930)

    def test_limit_cancellations_do_not_create_or_reallocate_orders(self):
        holdings = {(1, 0): 100}
        args = dict(
            base_demands={(0, 0): 200, (1, 0): -100},
            close_holdings=holdings,
            settled_cash_cents=(500000, 0),
            close_price_cents={0: 1000},
            star_mask={},
            instrument_code={0: "A"},
            signal_date="2025-03-03",
            trade_date="2025-03-04",
        )
        frozen = freeze_close_orders(**args)
        self.assertEqual(frozen.orders[0].crossed, (100, -100))
        self.assertEqual(frozen.orders[0].external, (100, 0))
        auction = dict(
            auction_date="2025-03-04",
            opening_cash_cents=(500000, 0),
            opening_holdings=holdings,
            open_price_cents={0: 900},
            can_buy={0: True},
            can_sell={0: True},
        )
        fill = settle_frozen_open(frozen, **auction)
        self.assertEqual(fill.flows, {(0, 0): 100, (1, 0): 0})
        self.assertEqual(fill.external_shares[0], 100)
        auction["opening_holdings"] = {(1, 0): 200}
        self.assertEqual(settle_frozen_open(frozen, **auction).external_shares[0], 0)

    def test_tie_break_uses_original_channel_rank_and_fee_sensitivity(self):
        args = dict(
            base_demands={},
            close_holdings={},
            settled_cash_cents=(101000,),
            close_price_cents={0: 1000, 1: 1000},
            star_mask={},
            instrument_code={0: "Z", 1: "A"},
            signal_date="2025-03-03",
            trade_date="2025-03-04",
            topup_seats=[
                TopupSeat(0, 0, 2, 60000, 200000),
                TopupSeat(0, 1, 1, 60000, 200000),
            ],
        )
        orders = freeze_close_orders(**args).orders
        self.assertEqual({o.security: sum(o.external) for o in orders}, {0: 0, 1: 100})
        # On CNY 30,000 the lower tariff hits its minimum. Transfer fee still applies.
        self.assertEqual(
            _contract.default_buy_fee_cents(
                3000000, "2025-03-04", commission_rate=0.00012
            ),
            530,
        )
        self.assertEqual(_contract.default_buy_fee_cents(3000000, "2025-03-04"), 930)

    def test_attribution_compares_same_state_external_fills(self):
        row = audit_net_order(
            260, 260, 300, 300, 10, same_state_base_external_shares=200
        )
        self.assertEqual(
            (row.filled, row.off_plan_signed, row.topup_overfill), (2600, 400, 400)
        )
        for plan in (0, -100):
            row = audit_net_order(
                plan, plan, 100, 100, 10, same_state_base_external_shares=0
            )
            self.assertEqual(
                (row.filled, row.off_plan_signed, row.topup_overfill), (0, 1000, 1000)
            )
        untouched = audit_net_order(
            260, 260, 300, 300, 10, same_state_base_external_shares=300
        )
        self.assertEqual(untouched.topup_overfill, 0)
        lower = audit_net_order(0, 0, 0, 0, 10, same_state_base_external_shares=100)
        self.assertEqual(
            (lower.topup_off_plan_delta_signed, lower.topup_overfill), (-1000.0, 0.0)
        )

    def test_frozen_snapshot_rejects_unknown_money_and_wrong_auction_date(self):
        args = dict(
            base_demands={(0, 0): 100.0},
            close_holdings={},
            settled_cash_cents=(np.int64(200000),),
            close_price_cents={0: np.int64(1000)},
            star_mask={},
            instrument_code={0: "A"},
            signal_date="2025-03-03",
            trade_date="2025-03-04",
        )
        frozen = freeze_close_orders(**args)
        for field, value in (
            ("settled_cash_cents", (float("nan"),)),
            ("close_price_cents", {0: float("nan")}),
            ("settled_cash_cents", (float("inf"),)),
            ("signal_date", "2025-03-04"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                freeze_close_orders(**(args | {field: value}))
        auction = dict(
            opening_cash_cents=(np.int64(200000),),
            opening_holdings={},
            open_price_cents={0: np.int64(999)},
            can_buy={0: True},
            can_sell={0: True},
            auction_date="2025-03-04",
        )
        self.assertEqual(settle_frozen_open(frozen, **auction).external_shares[0], 100)
        for field, value in (
            ("opening_cash_cents", (float("nan"),)),
            ("open_price_cents", {0: float("nan")}),
            ("can_buy", {0: float("nan")}),
            ("auction_date", "2025-03-05"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                settle_frozen_open(frozen, **(auction | {field: value}))

    def test_independent_2m_and_5m_decision_verdicts(self):
        self.assertEqual(
            evaluate_tier_verdict(
                capital_cny=2_000_000,
                self_financing_ok=True,
                continuous_accounting_ok=True,
                phase_fill_rates={
                    0: (0.935, 0.942),
                    **{i: (0.918, 0.921) for i in range(1, 5)},
                },
                mean_cash_segments=(0.048, 0.055),
                min_comm_rates=(0.18, 0.16),
                paired_mean_vs_same_tier_bp=18.5,
                active_ir_all=1.42,
                ep48_same_tier_active_ir=0.8326,
                paired_mean_vs_20m_bp=-3.2,
                ci95_lower_vs_20m_bp=-19.5,
                realized_betas=(0.82, 0.76),
            ),
            "pass_engineering_viable",
        )
        self.assertEqual(
            evaluate_tier_verdict(
                capital_cny=5_000_000,
                self_financing_ok=True,
                continuous_accounting_ok=True,
                phase_fill_rates={
                    0: (0.94, 0.95),
                    1: (0.89, 0.94),
                },  # Worst phase < 90% fails!
                mean_cash_segments=(0.05, 0.05),
                min_comm_rates=(0.12, 0.11),
                paired_mean_vs_same_tier_bp=8.0,
                active_ir_all=1.45,
                ep48_same_tier_active_ir=1.2962,
                paired_mean_vs_20m_bp=-1.0,
                ci95_lower_vs_20m_bp=-14.0,
                realized_betas=(0.84, 0.78),
            ),
            "fail_fill_rate_gate",
        )

    def test_verdict_rejects_missing_segment_statistics_and_broken_continuous_account(
        self,
    ):
        args = dict(
            capital_cny=2_000_000,
            self_financing_ok=True,
            continuous_accounting_ok=True,
            phase_fill_rates={i: (0.95, 0.92) for i in range(5)},
            mean_cash_segments=(0.05, 0.05),
            min_comm_rates=(0.1, 0.1),
            paired_mean_vs_same_tier_bp=3.0,
            active_ir_all=1.3,
            ep48_same_tier_active_ir=0.83,
            paired_mean_vs_20m_bp=-2.0,
            ci95_lower_vs_20m_bp=-20.0,
            realized_betas=(0.85, 0.79),
        )
        for field, bad in (
            ("ci95_lower_vs_20m_bp", float("nan")),
            ("realized_betas", (0.85,)),
            ("phase_fill_rates", {i: (0.91, 0.94) for i in range(4)}),
            (
                "phase_fill_rates",
                {i: (0.91, float("nan") if i == 1 else 0.91) for i in range(5)},
            ),
            ("continuous_accounting_ok", float("nan")),
            ("mean_cash_segments", (0.05, None)),
            ("min_comm_rates", (-0.1, 0.1)),
            ("paired_mean_vs_20m_bp", float("inf")),
        ):
            with self.subTest(field=field):
                self.assertEqual(
                    evaluate_tier_verdict(**(args | {field: bad})),
                    "unevaluable_incomplete_metrics",
                )
        self.assertEqual(
            evaluate_tier_verdict(**(args | {"continuous_accounting_ok": False})),
            "fail_accounting_or_self_financing",
        )


if __name__ == "__main__":
    unittest.main()

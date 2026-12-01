"""Acceptance fixtures for the revised registration, independent of EP48 returns."""
from pathlib import Path
import sys
import unittest

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
sys.path.insert(0, str(ROOT.parent / "47_ridge_liquidity_csi300/execution_r2/code"))
from broker47 import charges, split_order
from registration_contract import (
    Lot, audit_net_order, capacity_5m, new_lot, relay_order, segment_fill_rates,
    select_carveout, settle_due,
)
from verify_registration import verify


def broker(deltas, *, held=0, canbuy=True, cansell=True, star=False):
    return split_order(np.array(deltas, dtype=float), held, 10.0, "2025-03-04",
                       canbuy, cansell, star)


def buy_fee(value_cents, session):
    return round(100 * sum(charges(value_cents / 100, "2025-03-04", True)))


class RegistrationRevisionTwo(unittest.TestCase):
    def test_archive_and_primary(self):
        self.assertEqual(verify(ROOT / "revisions/1/registration.sha256"), 27)
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
        self.assertEqual(cfg["L1"]["statistics"]["segment_month_counts"], [49, 18])
        self.assertEqual(cfg["L1"]["statistics"]["bootstrap"]["seed"], 4601)
        self.assertEqual(cfg["decision"]["noninferiority_margin_bp_per_month"], 5)
        self.assertEqual(cfg["C1"]["gate_threshold"], .90)

    def test_disjoint_order_parity(self):
        # Each symbol belongs to just one leg, both legs have sufficient cash.
        for demands, inventory in [([290, 0], 0), ([0, -137], 137)]:
            together = broker(demands, held=inventory)
            isolated = broker([next(x for x in demands if x)], held=inventory)
            self.assertEqual(sum(together[1]), sum(isolated[1]))
            np.testing.assert_equal(together[2], isolated[2])
            self.assertAlmostEqual(sum(together[3]), sum(isolated[3]))

    def test_merged_lots_and_minimum_commission(self):
        self.assertEqual(sum(broker([60, 60])[1]), 100)
        self.assertEqual(2 * sum(broker([60])[1]), 0)
        self.assertEqual(sum(broker([100, 100])[1]), 200)
        self.assertEqual(broker([100, 100])[2][0], 5)
        self.assertEqual(2 * broker([100])[2][0], 10)
        self.assertEqual(sum(broker([100, 99], star=True)[1]), 0)
        self.assertEqual(sum(broker([100, 101], star=True)[1]), 201)

    def test_internal_cross_partial_fills_and_directional_block(self):
        flow, ext, fees, _ = broker([100, -100], held=100)
        np.testing.assert_equal(flow, [100, -100])
        np.testing.assert_equal(ext, [0, 0])
        self.assertEqual(sum(fees), 0)
        flow, ext, fees, phasefees = broker([260, -100], held=100)
        np.testing.assert_equal(flow, [200, -100])
        self.assertEqual(sum(ext), 100)
        self.assertAlmostEqual(sum(fees), sum(phasefees))
        flow, ext, fees, _ = broker([100, -100], held=100, canbuy=False)
        np.testing.assert_equal(flow, [0, -100])
        self.assertEqual(sum(ext), -100)
        self.assertGreater(fees[2], 0)

    def test_net_plan_cash_trim_and_lot_remainder(self):
        blocked = audit_net_order(200, 0, 0, 0, 10)
        buy = audit_net_order(300, 300, 215, 200, 10)
        sell = audit_net_order(-100, -100, -100, -100, 10)
        self.assertEqual((buy.tradable - buy.after_cash, buy.after_cash - buy.filled), (850, 150))
        self.assertEqual(segment_fill_rates(iter([blocked, buy, sell])), (.5, .75))
        self.assertEqual(segment_fill_rates([blocked]), (0, None))
        self.assertEqual(segment_fill_rates([]), (None, None))
        with self.assertRaises(ValueError):
            audit_net_order(-1, 0, 0, 0, float("nan"))

    def test_net_direction_and_unmatched_actual_fills(self):
        for plan, eligible, actual, matched, extra in [
            (50, 150, 100, 500, 500), (50, -100, -100, 0, -1000),
            (0, -100, -100, 0, -1000), (-100, -100, -100, 1000, 0),
        ]:
            row = audit_net_order(plan, eligible, eligible, actual, 10)
            self.assertEqual((row.filled, row.off_plan_signed), (matched, extra))
            self.assertEqual(np.sign(plan) * row.filled + row.off_plan_signed, actual * 10)

    def test_5m_is_an_independent_two_segment_verdict(self):
        self.assertEqual(capacity_5m([.90, .93], [.89, .90]), "b_clears_m2_bottleneck")
        self.assertEqual(capacity_5m([.90, .93], [.90, .91]), "both_pass")
        self.assertEqual(capacity_5m([.90, .93], [.89, .93]), "criterion_not_met")
        self.assertEqual(capacity_5m([None, .93], [.89, .90]), "unevaluable")

    def test_ep46_original_denominator(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
        metrics = pd.read_csv(ROOT / cfg["sources"]["ep46_legacy_metrics"])
        rows = metrics[(metrics.arm == "mix") & (metrics.capital == 5000000) &
                       (metrics.tariff == "full")].set_index("scope").loc[["seg1", "seg2"]]
        rate = rows.filled / rows.planned_external
        np.testing.assert_allclose(rate, rows.fill_rate)
        expected = cfg["motivation"]["prior_evidence"]["ep46_e2a_5m_cny_dual_book_fill_rates"]
        np.testing.assert_array_equal(rate.round(4), expected)

    def test_h1_source_band_and_window(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
        src = pd.read_csv(ROOT / cfg["sources"]["ep47_h1_attribution"])
        impact = src[(src.book == "H5_T10") & (src.scheme == "impact")]
        top = impact[impact.band == "1-10"]
        subsets = {"all_ranks_all_windows": impact, "ranks_1_to_10_all_windows": top,
                   "ranks_1_to_10_first5": top[top.window == "first5"]}
        expected = cfg["motivation"]["prior_evidence"]["ep47_h1_impact_net_contribution_summed_in_segment_initial_capital_units"]
        for key, rows in subsets.items():
            for stratum, fraction in expected[key].items():
                self.assertAlmostEqual(rows.loc[rows.stratum == stratum, "net_pnl"].sum(), fraction, places=4)

    def test_ridge_readmission_and_another_alpha_candidate(self):
        n = 100
        ranks = {j: j + 1 for j in range(n)}
        order = [0, 94, 95, 96] + [j for j in ranks if j not in {0, 94, 95, 96}]
        h5 = {j: i + 1 for i, j in enumerate(order)}
        ok = {j: j != 0 for j in ranks}
        off, alpha_off = select_carveout(n, ranks, h5, ok, set(), False)
        on, alpha_on = select_carveout(n, ranks, h5, ok, set(), True)
        self.assertEqual(alpha_off, [0, 94, 95])
        self.assertEqual(alpha_on, [94, 95, 96])
        self.assertIn(0, set(off) & set(on))

    def test_due_applies_only_to_new_confirmed_shares(self):
        old = Lot(0, 80, 110)
        for reason, rank, due in [("high", 41, 105), ("high", 40, 110),
                                  ("missing", 41, 110), ("thin", 41, 110)]:
            fresh = new_lot(1, 120, 100, is_alpha=True, stratum=reason, ridge_rank=rank, ridge_bound=40)
            self.assertEqual(fresh.due, due)
            lots = [old, fresh]
            self.assertEqual(settle_due(lots, 105, 0), sorted(lots, key=lambda lot: (lot.due, lot.lot_id)))
            if due == 105:
                pending = settle_due(lots, 105, 100)
                self.assertIn(old, pending)
                self.assertIn(Lot(1, 20, 105), pending)
                self.assertEqual(settle_due(pending, 110, 25), [Lot(0, 75, 110)])

    def test_relay_cash_clock_quantity_and_no_substitute(self):
        def order(cash_day, cents, segment_end=120):
            return relay_order("X", cash_day, 110, segment_end, cents, 1000,
                               star=False, buy_fee_cents=buy_fee)
        self.assertIsNone(order(105, 100000))  # Cash covers 100 shares but not the fee.
        ticket = order(105, 200000)
        self.assertEqual((ticket.instrument, ticket.session, ticket.shares, ticket.due), ("X", 106, 100, 110))
        self.assertIsNone(order(109, 300000))
        self.assertIsNone(order(107, 300000, segment_end=108))
        self.assertEqual(order(107, 300000).session, 108)
        _, external, _, _ = broker([ticket.shares], canbuy=False)
        self.assertEqual(sum(external), 0)
        self.assertLessEqual(1000 * ticket.shares + buy_fee(1000 * ticket.shares, 106), ticket.budget_cents)

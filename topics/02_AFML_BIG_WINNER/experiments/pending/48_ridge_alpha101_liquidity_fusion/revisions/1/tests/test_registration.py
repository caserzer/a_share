"""Contract and boundary tests for EP48 Revision 1 pre-execution registration."""

from pathlib import Path
import sys
import unittest
import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
from verify_registration import verify


def exact_liquid_mask(amihud20_raw: np.ndarray, min_valid: int = 30) -> np.ndarray:
    """Exact rational tertile predicate: 3 * rank_avg <= 2 * N_ami with N_ami >= 30."""
    finite = np.isfinite(amihud20_raw)
    n_ami = int(finite.sum())
    out = np.zeros(len(amihud20_raw), dtype=bool)
    if n_ami < min_valid:
        return out
    ranks = pd.Series(amihud20_raw[finite]).rank(method="average", ascending=True).to_numpy()
    out[finite] = (3.0 * ranks) <= (2.0 * n_ami)
    return out


def select_carveout(
    n: int,
    r_rank: dict[int, int],
    q_rank: dict[int, int],
    liq_ok: dict[int, bool],
    held_p: set[int],
    filter_illiq: bool = True,
) -> tuple[list[int], list[int]]:
    """Deterministic two-step single-book seat selector for B and B_unfilt."""
    k = n // 10
    if k <= 0:
        return [], []
    l_r = min(n, (135 * k + 99) // 100)
    l_h = min(n, max(10, (15 * n + 99) // 100))
    m_cap = min(k, (3 * k + 5) // 10)

    by_q = sorted(q_rank, key=lambda j: q_rank[j])
    by_r = sorted(r_rank, key=lambda j: r_rank[j])

    def alpha_ok(j: int) -> bool:
        return bool(liq_ok[j]) if filter_illiq else True

    alpha_keep = [
        j
        for j in by_q
        if j in held_p and alpha_ok(j) and (q_rank[j] <= 10 or (q_rank[j] <= l_h and r_rank[j] > l_r))
    ][:m_cap]
    alpha_keep_set = set(alpha_keep)
    alpha_new = [
        j
        for j in by_q
        if j not in held_p and j not in alpha_keep_set and alpha_ok(j) and q_rank[j] <= 10
    ][: m_cap - len(alpha_keep)]
    c_alpha = alpha_keep + alpha_new
    alpha_set = set(c_alpha)

    rem = k - len(c_alpha)
    ridge_keep = [j for j in by_r if j not in alpha_set and j in held_p and r_rank[j] <= l_r][:rem]
    ridge_keep_set = set(ridge_keep)
    ridge_new = [
        j for j in by_r if j not in alpha_set and j not in ridge_keep_set
    ][: rem - len(ridge_keep)]
    choice = c_alpha + ridge_keep + ridge_new
    return choice, c_alpha


def assign_exit5_maturity(
    entry_day: int,
    seg_end: int,
    choice: list[int],
    c_alpha: list[int],
    r_rank: dict[int, int],
    liq_ok: dict[int, bool],
    n: int,
) -> dict[int, int]:
    """Maturity assignment for B_exit5: only pure high-illiquidity Alpha seats get e+5."""
    k = n // 10
    l_r = min(n, (135 * k + 99) // 100)
    alpha_set = set(c_alpha)
    maturities: dict[int, int] = {}
    for j in choice:
        pure_illiq_alpha = (j in alpha_set) and (not liq_ok[j]) and (r_rank[j] > l_r)
        maturities[j] = entry_day + 5 if (pure_illiq_alpha and entry_day + 5 <= seg_end) else entry_day + 10
    return maturities


class TestEP48Registration(unittest.TestCase):
    def test_manifest_and_config_contract(self):
        count = verify(ROOT / "registration.sha256")
        self.assertGreaterEqual(count, 25)
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["experiment"]["id"], "EP48")
        self.assertEqual(cfg["experiment"]["revision"], 1)
        self.assertEqual(cfg["experiment"]["status"], "registered_pending_execution")
        self.assertEqual(cfg["L1"]["primary_contrast"], "B_minus_M2")
        self.assertEqual(cfg["L1"]["primary_initial_CNY_per_arm"], 20000000)
        for key, rel in cfg["sources"].items():
            self.assertTrue((ROOT / rel).exists(), f"missing source {key}: {rel}")

    def test_exact_tertile_boundary_and_thin_cross_section(self):
        # N_ami = 297: rank 198 is exact 2/3 -> True; tied rank 198.5 -> False
        arr = np.arange(1, 298, dtype=float)
        mask = exact_liquid_mask(arr, min_valid=30)
        self.assertEqual(int(mask.sum()), 198)
        self.assertTrue(mask[197])   # rank 198.0: 3*198 = 594 <= 594
        self.assertFalse(mask[198])  # rank 199.0: 3*199 = 597 > 594

        tied = arr.copy()
        tied[197] = tied[198] = 198.5  # positions 198 & 199 tie -> rank_avg = 198.5
        mask_tied = exact_liquid_mask(tied, min_valid=30)
        self.assertFalse(mask_tied[197])
        self.assertFalse(mask_tied[198])
        self.assertEqual(int(mask_tied.sum()), 197)

        # Missing values and thin cross-section (<30)
        with_nan = np.r_[np.arange(1, 35, dtype=float), [np.nan, np.inf]]
        mask_nan = exact_liquid_mask(with_nan, min_valid=30)
        self.assertFalse(mask_nan[-1])
        self.assertFalse(mask_nan[-2])

        thin = exact_liquid_mask(np.arange(25, dtype=float), min_valid=30)
        self.assertFalse(thin.any())

    def test_ridge_incumbent_does_not_consume_alpha_quota(self):
        n = 295  # K = 29, L_R = 40, L_H = 45, M = 9
        universe = list(range(n))
        r_rank = {j: j + 1 for j in universe}
        # Put stocks 200..209 as H5 Top 1..10; stock 5 (r=6 <= 40) happens to have q=28 <= 45
        h5_order = list(range(200, 210)) + [5] + [j for j in universe if j not in set(range(200, 210)) | {5}]
        q_rank = {j: idx + 1 for idx, j in enumerate(h5_order)}
        liq_ok = {j: True for j in universe}
        held_p = {5}

        choice, c_alpha = select_carveout(n, r_rank, q_rank, liq_ok, held_p, filter_illiq=True)
        self.assertEqual(len(choice), 29)
        self.assertEqual(len(c_alpha), 9)
        self.assertNotIn(5, c_alpha)  # stock 5 does not waste an Alpha slot
        self.assertIn(5, choice)      # stock 5 is retained by ridge_keep in step 2
        self.assertEqual(c_alpha, list(range(200, 209)))

    def test_all_illiquid_top10_falls_back_to_exact_rbuf(self):
        n = 290  # K = 29, L_R = 40
        universe = list(range(n))
        r_rank = {j: j + 1 for j in universe}
        h5_order = list(range(250, 260)) + [j for j in universe if j < 250 or j >= 260]
        q_rank = {j: idx + 1 for idx, j in enumerate(h5_order)}
        # All H5 Top-10 (250..259) are high-illiquidity
        liq_ok = {j: (j < 250) for j in universe}
        held_p = {30, 35, 100}  # 30 and 35 are inside L_R=40; 100 is outside both

        choice, c_alpha = select_carveout(n, r_rank, q_rank, liq_ok, held_p, filter_illiq=True)
        self.assertEqual(c_alpha, [])
        self.assertEqual(len(choice), 29)
        # Exact Rbuf behavior: retain {30, 35}, fill remaining 27 from r=1..27 (indices 0..26)
        expected_rbuf = [30, 35] + list(range(27))
        self.assertEqual(choice, expected_rbuf)

    def test_exit5_preserves_10d_maturity_when_inside_ridge_buffer(self):
        n = 290  # K = 29, L_R = 40
        universe = list(range(n))
        r_rank = {j: j + 1 for j in universe}
        # Stock 11 has r=12 <= 40 AND q=1 <= 10 AND is illiquid; stock 200 has r=201 > 40 AND q=2 <= 10 AND is illiquid
        h5_order = [11, 200] + [j for j in universe if j not in {11, 200}]
        q_rank = {j: idx + 1 for idx, j in enumerate(h5_order)}
        liq_ok = {j: (j not in {11, 200}) for j in universe}

        choice, c_alpha = select_carveout(n, r_rank, q_rank, liq_ok, set(), filter_illiq=False)
        maturities = assign_exit5_maturity(100, 500, choice, c_alpha, r_rank, liq_ok, n)
        self.assertEqual(maturities[11], 110)   # inside Ridge buffer -> full 10 sessions
        self.assertEqual(maturities[200], 105)  # pure illiquid Alpha -> 5-session early exit


if __name__ == "__main__":
    unittest.main()

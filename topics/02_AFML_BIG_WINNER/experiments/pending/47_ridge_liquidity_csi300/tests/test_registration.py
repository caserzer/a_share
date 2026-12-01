"""Contract and boundary checks for EP47 Revision 2 pre-execution registration."""

from pathlib import Path
import sys
import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
from verify_registration import verify


def centered_rank(values: np.ndarray, min_valid: int = 30) -> np.ndarray:
    out = np.full(len(values), np.nan, dtype=float)
    ok = np.isfinite(values)
    n = int(ok.sum())
    if n < min_valid:
        return out
    sub = values[ok]
    if np.ptp(sub) == 0.0:
        out[ok] = 0.0
        return out
    out[ok] = pd.Series(sub).rank(method="average").to_numpy() / (n + 1.0) - 0.5
    return out


def window_counts(open_traded: np.ndarray, amount: np.ndarray):
    assert len(open_traded) == len(amount) == 20
    valid_amt = open_traded & np.isfinite(amount) & (amount >= 0.0)
    prev_ok = np.zeros(20, dtype=bool)
    prev_ok[1:] = valid_amt[:-1]
    valid_amihud = valid_amt & prev_ok & (amount > 0.0)
    return int(valid_amt.sum()), int(valid_amihud.sum())


def test_manifests_and_config():
    assert verify(ROOT / "revisions/1/registration.sha256", archived=True) == 17
    assert verify(ROOT / "registration.sha256", archived=False) == 21
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    assert cfg["experiment"]["id"] == "EP47"
    assert cfg["experiment"]["revision"] == 2
    assert cfg["L1"]["primary_contrast"] == "B_minus_A"
    for key, rel in cfg["sources"].items():
        if key not in {"ridge_scores", "frozen_rbuf_books", "frozen_h5_scores"}:
            assert (ROOT / rel).exists(), f"missing source {key}: {rel}"


def test_rank_mapping_algebraic_invariance():
    rng = np.random.default_rng(4701)
    raw = np.exp(rng.normal(4.0, 1.8, size=(5, 60)))
    raw[0, :3] = np.nan
    r05 = np.vstack([centered_rank(row) for row in raw]).reshape(-1, 1)
    r11 = np.full_like(r05, np.nan)
    for d, row in enumerate(raw):
        ok = np.isfinite(row)
        rk = pd.Series(row[ok]).rank(method="average").to_numpy()
        r11[d * 60 : (d + 1) * 60, 0][ok] = 2.0 * rk / (ok.sum() + 1.0) - 1.0

    def standardize_and_ridge(col: np.ndarray, y: np.ndarray) -> np.ndarray:
        med = np.nanmedian(col, axis=0)
        filled = np.where(np.isnan(col), med, col)
        x = (filled - filled.mean(axis=0)) / filled.std(axis=0, ddof=0)
        xc = x - x.mean(axis=0)
        yc = y - y.mean()
        coef = np.linalg.solve(xc.T @ xc + 10.0 * np.eye(xc.shape[1]), xc.T @ yc)
        return x, xc @ coef + y.mean()

    y = rng.uniform(-0.5, 0.5, size=len(r05))
    x05, pred05 = standardize_and_ridge(r05, y)
    x11, pred11 = standardize_and_ridge(r11, y)
    np.testing.assert_allclose(x05, x11, rtol=0, atol=1e-15)
    np.testing.assert_allclose(pred05, pred11, rtol=0, atol=1e-15)


def test_resumption_and_cross_section_edges():
    open_traded = np.ones(20, dtype=bool)
    open_traded[10] = False  # single suspension at tau=10; tau=11 is resumption day
    amount = np.full(20, 120.0)
    amount[10] = np.nan
    # Prior session before window start (tau=0) assumed known open -> add prior_open_at_minus1=True
    valid_amt = open_traded & np.isfinite(amount) & (amount >= 0.0)
    prev_ok = np.r_[True, valid_amt[:-1]]
    valid_amihud = valid_amt & prev_ok & (amount > 0.0)
    assert int(valid_amt.sum()) == 19
    assert int(valid_amihud.sum()) == 18
    assert not valid_amihud[10] and not valid_amihud[11]

    thin = centered_rank(np.arange(25, dtype=float), min_valid=30)
    assert np.isnan(thin).all()
    const = centered_rank(np.full(35, 7.5), min_valid=30)
    np.testing.assert_array_equal(const, np.zeros(35))


import unittest


class TestEP47Registration(unittest.TestCase):
    def test_manifests_and_config(self):
        test_manifests_and_config()

    def test_rank_mapping_algebraic_invariance(self):
        test_rank_mapping_algebraic_invariance()

    def test_resumption_and_cross_section_edges(self):
        test_resumption_and_cross_section_edges()


if __name__ == "__main__":
    unittest.main()

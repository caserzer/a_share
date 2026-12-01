"""Cross-check the registered deliverables and seal the files in this execution directory."""

from base import *
from m5_books import timing
from r2_fit import medians
from transfers import split_cent
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching
import csv, gzip, hashlib, json, re
from concurrent.futures import ThreadPoolExecutor


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def checks():
    package = OUT.parent
    res = []

    def check_item(name, condition, evidence):
        if not condition:
            raise ValueError((name, evidence))
        res.append(dict(check=name, passed=True, evidence=evidence))

    reg = pd.read_csv(package / "run_register.csv")
    expected = set("E2a E2b M3 M4 B3 B4 B5 I2 I3 M5 R2 D4 D5".split())
    check_item(
        "all registered experiments",
        set(reg.id) == expected
        and reg.id.is_unique
        and all((package / p).is_file() for p in reg["主要证据"]),
        "12 experiments, 13 separately reported items",
    )
    files = pd.read_csv(OUT / "verified_hashes.csv")
    check_item(
        "frozen inputs",
        len(files) == 6027 and files.expected.eq(files.actual).all(),
        "6027 matching file-content hashes",
    )
    for path, n in [
        ("B3_B4/contrasts.csv", 67),
        ("M5/contrasts.csv", 67),
        ("R2/contrasts.csv", 67),
        ("I3/contrasts.csv", 58),
    ]:
        z = pd.read_csv(OUT / path).query("stage=='all'")
        check_item(path, z.n.eq(n).all(), str(n) + " paired months")
    im = pd.read_csv(OUT / "I2/heldout_contrasts.csv").query(
        "comparison=='B_A' and not omit_transition"
    )
    check_item(
        "sector primary",
        im.n.to_list() == [28, 12, 18, 58]
        and np.isclose(im.bp.iloc[-1], 0.45271429096),
        "three paired stages",
    )
    exp = pd.read_csv(OUT / "E2a/gate.csv")
    minimum = exp[exp.daily_gate].groupby("arm").capital.min().to_dict()
    check_item(
        "external filled value",
        minimum == dict(Rbuf=5000000, mix=20000000),
        str(minimum),
    )
    z = pd.read_csv(OUT / "E2a/reconciliation.csv")
    check_item(
        "RMB allocations",
        z.external_share_error.eq(0).all()
        and z.fee_error_cent.eq(0).all()
        and z.cash_error.max() < 0.01
        and z.equity_error.max() < 0.01,
        "shares, fees, subaccount cash and marks",
    )
    m4 = pd.read_parquet(OUT / "M4/daily.parquet")
    check_item(
        "M4 transfer accounting",
        np.allclose(m4.nav, m4.ridge + m4.H5 + m4.in_transit)
        and m4.groupby("arm").size().eq(1391).all()
        and m4.bridge_pass.all(),
        "continuous 1391 sessions for four active variants",
    )
    c = pd.read_parquet(OUT / "M4/arrival_clock.parquet")
    check_item(
        "M4 equal recipient sleeve budgets",
        c.groupby(["arm", "sent"]).budget.nunique().eq(1).all(),
        "arrival and phase ledger",
    )
    costs = pd.read_parquet(OUT / "B3_B4/b4_gross_fee_bridge.parquet")
    check_item(
        "B4 pnl",
        np.allclose(costs.net_gain, costs.gross_opportunity - costs.fees, atol=1e-10),
        "daily replacement and fee decomposition",
    )
    z = pd.read_parquet(OUT / "E2b/paired_fills.parquet")
    w = pd.read_parquet(OUT / "E2b/windows.parquet")
    check_item(
        "intraday units and orders",
        (z.requested == z.filled + z.remaining).all()
        and (z.requested == z.twap_filled + z.twap_remaining).all()
        and len(z) > 0
        and w[w.certified].date.nunique() == 1,
        "window-specific live source coverage",
    )
    v = np.array([1.0, 1.0, 2.0])
    a = np.array([[1.0], [3.0], [9.0]])
    check_item(
        "R2 weights",
        np.isclose(v.sum() ** 2 / (v @ v), 8 / 3)
        and medians(a, v)[0] == 6
        and medians(np.array([[2.0], [8.0]]), np.ones(2))[0] == 5,
        "weighted median and Neff examples",
    )
    cm = pd.read_parquet(OUT / "I2/matching_capacity.parquet")
    limit = np.minimum(cm.k, cm.n - cm.k)
    check_item(
        "strict matching capacity",
        np.array_equal(cm.upper, limit)
        and (cm.actual_mean <= cm.feasible + 1e-10).all()
        and (cm.feasible <= limit).all()
        and (
            maximum_bipartite_matching(
                csr_matrix(np.ones((25, 15))), perm_type="column"
            )
            >= 0
        ).sum()
        == 15,
        "with 40 names and 25 targets at most 15 matches, fixed 20% = 8",
    )
    check_item(
        "M5 frozen candidate boundary",
        timing(set(), np.arange(4), 2, set(), {0, 2}) == [0],
        "K+1 excluded",
    )
    check_item(
        "D4 equal cash return",
        np.all(split_cent(50000000, np.ones(10)) == 5000000),
        "CNY500000 in ten equal pieces",
    )
    d = pd.read_csv(OUT / "D4/hedge_attribution.csv")
    p = d.query("mode=='dynamic' and scope in ['2022','2023']")
    check_item(
        "funded hedge deadline",
        p.days_short_after_transfer.to_list() == [5, 0],
        "2022 and 2023",
    )
    g = pd.read_parquet(OUT / "D5/pilot_stock_days.parquet")
    gate = pd.read_csv(OUT / "D5/joint_gate.csv").iloc[0]
    check_item(
        "D5 fixed denominator",
        len(g) == 13064
        and g.traced.sum() == gate.joint
        and (g.traced <= g.tranche_ceiling).all()
        and g.tranche_ceiling.mean() < 0.85,
        "strict intersection and fixed-source ceiling",
    )
    receipts = list((OUT / "sources").glob("*/*.json.receipt"))
    for p in receipts:
        d = json.loads(p.read_text())
        f = p.with_suffix(".gz")
        assert (
            hashlib.sha256(gzip.decompress(f.read_bytes())).hexdigest() == d["sha256"]
        )
    check_item(
        "raw provider receipts",
        len(receipts) > 1300,
        str(len(receipts)) + " verified uncompressed responses",
    )
    text = (package / "REPORT.md").read_text()
    urls = re.findall(r"\]\(([^)]+)\)", text)
    check_item(
        "local report links",
        all(
            (package / p).exists()
            for p in urls
            if not p.startswith("https:") and p != "sha256.csv"
        ),
        str(len(urls)) + " source and local links",
    )
    save("acceptance.csv", pd.DataFrame(res))


def manifest():
    root = OUT.parent
    paths = sorted(
        p
        for p in root.rglob("*")
        if p.is_file()
        and p.name != "sha256.csv"
        and "__pycache__" not in p.parts
        and ".ruff_cache" not in p.parts
    )
    with ThreadPoolExecutor(4) as pool:
        hashes = list(pool.map(digest, paths))
    dest = root / "sha256.csv"
    with dest.open("w") as f:
        w = csv.writer(f)
        w.writerow(["path", "bytes", "sha256"])
        w.writerows(
            (str(p.relative_to(root)), p.stat().st_size, h)
            for p, h in zip(paths, hashes)
        )
    with dest.open() as f:
        rows = list(csv.DictReader(f))
    with ThreadPoolExecutor(4) as pool:
        assert all(pool.map(lambda r: digest(root / r["path"]) == r["sha256"], rows))
    print("Verified", len(rows), "files in new package")


if __name__ == "__main__":
    checks()
    manifest()

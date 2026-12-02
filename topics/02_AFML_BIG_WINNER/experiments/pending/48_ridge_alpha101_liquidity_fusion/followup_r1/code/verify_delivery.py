"""Validate registered item coverage, isolated financial replays, and delivery byte hashes."""

import hashlib
import json
import subprocess
from common48f import *
from supplement48f import NAMES
from verify_followup import verify_manifest


def sha(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify():
    fp = [
        verify_manifest(ROOT / name, ROOT if n != 1 else ROOT / "execution_r2")
        for n, name in enumerate(
            [
                "registration.sha256",
                "execution_r2/delivery.sha256",
                "revisions/followup/1/registration.sha256",
            ]
        )
    ]
    inv = pd.read_csv(OUT / "F0_data/source_inventory.csv")
    material = inv[inv.status == "materialized"]
    assert material.sha256.str.len().eq(64).all()
    oid = material.dropna(subset=["lfs_oid"])
    assert oid.lfs_oid.eq(oid.sha256).all()
    hist = pd.read_parquet(PRIVATE / "weights/snapshots.parquet").copy()
    hist["trade_date"] = pd.to_datetime(hist.trade_date).dt.strftime("%Y%m%d")
    for date, g in hist.groupby("trade_date"):
        prefix = str(pd.Timestamp(date).to_period("M"))
        f = PRIVATE / "weights" / (prefix + ".json")
        assert (
            sha(f) == json.loads(f.with_suffix(".receipt.json").read_text())["sha256"]
        )
        raw = json.loads(f.read_text())["data"]
        z = pd.DataFrame(raw["items"], columns=raw["fields"]).query("trade_date==@date")
        actual = z.set_index("con_code").weight.sort_index()
        reported = g.set_index("con_code").weight.sort_index()
        pd.testing.assert_series_equal(actual, reported, check_dtype=False)
    reco = pd.read_csv(OUT / "F0_data/reconciliation.csv")
    assert len(reco) == 20
    assert (reco[["listed_error", "pending_error"]] == 0).all().all()
    max_cny = reco[["cash", "receivable", "stock_value", "fee", "nav"]].max().max()
    assert max_cny < 0.005
    risk0 = pd.read_parquet(OUT / "risk_daily.parquet")
    dates = risk0[risk0.arm.isin(ARMS)]
    assert dates.groupby(["arm", "stage"]).size().unstack().eq([999, 389]).all().all()
    accts = pd.read_csv(OUT / "accounts.csv")
    from results48f import relbook

    for row in accts[accts.stage != 0].itertuples():
        dpath = book(row.arm, CAP, row.stage)
        st = json.loads((dpath / "status.json").read_text())
        assert st["status"] == "complete" and st["days"] == st["expected"] == row.days
    ranks = pd.read_parquet(
        SEALED / "F0/universe.parquet",
        columns=["entry_idx", "instrument", "q", "ami_ok"],
    )
    lookup = pd.read_csv(SEALED / "symbols.csv")
    ranks = ranks.merge(lookup, validate="m:1").rename(columns={"entry_idx": "i"})
    for seg in [1, 2]:
        targets = pd.read_parquet(
            book("H5_liq_strict_top10_cash", CAP, seg) / "targets.parquet"
        )
        joined = targets.merge(ranks, on=["i", "j"], validate="m:1")
        assert (
            len(joined) == len(targets)
            and joined.q.le(10).all()
            and joined.ami_ok.all()
        )
    coverage = pd.read_csv(OUT / "P1_1/coverage.csv", dtype={"period": str})
    assert coverage[["sector_coverage", "style_coverage"]].min().min() >= 0.99
    close_error = 0.0
    for f in sorted((OUT / "P1_1/daily").glob("*.parquet")):
        g = pd.read_parquet(f)
        z = pd.read_parquet(OUT / "P1_1/unexplained" / f.name)
        for method, t in g.groupby("method"):
            omitted = z[z.method == method]
            k = dates[(dates.arm == t.arm.iloc[0]) & (dates.stage == t.segment.iloc[0])]
            assert set(t.i).isdisjoint(omitted.i) and set(t.i) | set(omitted.i) == set(
                k.i
            )
            np.testing.assert_allclose(
                t.active, t.i.map(k.set_index("i").active), rtol=0, atol=1e-12
            )
        close_error = max(close_error, g.closure.abs().max())
    assert close_error < 1e-10
    pairs = pd.read_csv(OUT / "paired_statistics.csv").query("stage=='all'")
    assert set(pairs.n) == {67, 68}
    rc = OUT / "R1_2"
    assert (rc / "M2_liq_cut/boundary_components.csv").read_bytes() == (
        rc / "M2_liq_drift/boundary_components.csv"
    ).read_bytes()
    for k in NAMES:
        r = risk0[risk0.arm == k]
        m = pd.read_csv(OUT / "monthly.csv").query("arm==@k")
        assert (len(r), len(m)) == (1389, 68)
    geo = pd.read_parquet(OUT / "R1_3/geometry.parquet")
    assert len(geo) == 1389 and geo.signal_date.is_unique
    finite = geo.mean_distance.notna() & geo.pre_q90.notna()
    np.testing.assert_array_equal(
        geo.loc[finite, "state"].eq("OOD"),
        geo.loc[finite, "mean_distance"] > geo.loc[finite, "pre_q90"],
    )
    q = pd.read_csv(OUT / "R1_1/quadrants.csv")
    agg = (
        q.groupby(["arm", "stage", "axis"])
        .agg(n=("n", "sum"), active_sum=("active_sum", "sum"))
        .reset_index()
    )
    for t in agg.itertuples():
        active = dates[(dates.arm == t.arm) & (dates.stage == t.stage)].active
        assert len(active) == t.n and abs(active.sum() - t.active_sum) < 1e-12
    for f in (OUT / "R1_1/shadow").glob("*.parquet"):
        sh = pd.read_parquet(f)
        assert not sh.duplicated(["axis", "i"]).any() and sh.lag.between(1, 20).all()
    assert len(pd.read_csv(OUT / "P1_3/counterfactual.csv")) == 6
    return dict(
        parent_registration=fp[0],
        parent_delivery=fp[1],
        followup_registration=fp[2],
        materialized_sources=len(material),
        verified_lfs_payloads=len(oid),
        source_gaps=len(inv) - len(material),
        reconciled_book_segments=len(reco),
        max_reconstruction_error_cny=max_cny,
        max_attribution_closure=close_error,
        segmented_risk_days=[999, 389],
        segmented_months=[49, 18],
        continuous_ledger_days=1391,
        continuous_paired_returns=1389,
        continuous_complete_months=68,
        ood_signal_days=int(geo.state.eq("OOD").sum()),
        geometry_unknown_days=int(geo.state.eq("UNKNOWN").sum()),
    )


def files():
    return sorted(
        p
        for p in RUN.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.name != "delivery.sha256"
    )


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    info = verify()
    manifest = RUN / "delivery.sha256"
    if mode == "seal":
        (OUT / "verification.json").write_text(json.dumps(info, indent=2) + "\n")
        manifest.write_text(
            "".join(sha(p) + "  " + str(p.relative_to(RUN)) + "\n" for p in files())
        )
    expected = {
        name: check
        for check, name in (
            line.split("  ", 1) for line in manifest.read_text().splitlines()
        )
    }
    assert set(expected) == {str(p.relative_to(RUN)) for p in files()}
    for name, check in expected.items():
        assert sha(RUN / name) == check, name
    print(json.dumps(dict(**info, sealed_files=len(expected)), indent=2))

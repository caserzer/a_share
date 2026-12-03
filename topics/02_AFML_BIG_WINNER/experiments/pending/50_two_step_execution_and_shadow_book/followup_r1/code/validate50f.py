"""Independently check delivered coverage, frozen facts and accounting identities, then verify the receipt."""

import argparse
import json
from pathlib import Path
import subprocess
from runtime50f import (
    RUN,
    ROOT,
    OUT,
    CAP,
    MODES,
    np,
    pd,
    fc,
    verify,
    matrix,
    bookpath,
    read_book,
    jsonout,
)


def validate():
    cfg = verify.read_config()
    frozen = verify.verify_followup_registration(cfg)
    v1 = verify.verify_manifest(ROOT / "registration.sha256")
    delivery = verify.verify_manifest(
        ROOT / "execution_r1/delivery.sha256", ROOT / "execution_r1"
    )
    f0 = json.loads((OUT / "F0/verification.log").read_text().split("\n", 1)[1])
    assert len(f0["winddown_continuous_minus_segment"]) == 9
    a = pd.read_csv(OUT / "accounts.csv").set_index("book", verify_integrity=True)
    d = pd.read_parquet(OUT / "daily_accounts.parquet")
    audits = pd.read_csv(OUT / "accounting_audit.csv")
    mo = pd.read_csv(OUT / "monthly.csv")
    registered = {"_".join(map(str, t)) for t in matrix()}
    assert (
        len(registered) == 32
        and len(a) == 36
        and a.days.eq(1391).all()
        and len(audits) == 32
    )
    assert set(d.book) == set(a.index) and not d.duplicated(["book", "i"]).any()
    assert (
        d.groupby("book").size().eq(1391).all()
        and mo.groupby("book").size().eq(68).all()
    )
    assert not mo.duplicated(["book", "month"]).any()
    months = pd.period_range("2021-02", "2026-09", freq="M").astype(str).tolist()
    assert all(g.month.tolist() == months for _, g in mo.groupby("book"))
    assert np.abs(mo.net - mo.ridge - mo.h5).max() < 1e-12
    assert (
        audits.share_error.eq(0).all()
        and audits.shares_sold_beyond_signal_inventory.eq(0).all()
    )
    assert (
        audits.min_sleeve_cash.min() >= -1e-7
        and audits.filter(regex="_error$").max().max() < 0.005
    )
    archive = pd.read_csv(ROOT / cfg["sources"]["ep50_r1_accounts_csv"])
    reuse = 0
    due_qty = 0
    for t in matrix():
        clock, mode, phase, tariff = t
        key = "_".join(map(str, t))
        ac = a.loc[key]
        meta = json.loads((bookpath(t) / "source.json").read_text())
        if meta["reused"]:
            reuse += 1
            assert phase == 0 and clock in ("D_close", "D_nextopen")
            orig = archive.loc[
                (archive.capital == CAP)
                & archive.spec.eq("C5_scaled_nosub")
                & (archive.phase == phase)
                & (archive.segment == 0)
                & archive.clock.eq(clock)
                & archive.variant.eq("band" if mode == "band" else "base")
            ].iloc[0]
            for col in (
                "end_nav",
                "fill",
                "mean_cash",
                "min_rate",
                "IR",
                "beta",
                "TE",
                "net",
            ):
                assert np.isclose(orig[col], ac[col], rtol=0, atol=1e-7)
        term = read_book(t, "terminal")
        assert (
            abs(
                ((term.shares + term.pending) * term.open_mark_CNY).sum()
                - ac.terminal_stock_value
            )
            < 0.005
        )
        if clock in ("C_2step_proxy", "C_2step_strict", "raw_close"):
            due_qty += term.listed_due.sum()
            o = read_book(t, "orders")
            assert (o.i < d.i.max()).all()
    assert reuse == 4
    source = pd.read_csv(ROOT / cfg["sources"]["ep50_r1_p2_historical_csv"]).set_index(
        "book"
    )
    for mode in MODES:
        for field in ("net", "IR", "beta", "TE", "end_nav"):
            assert np.isclose(
                a.at["S20_knn_" + mode, field],
                source.at["knn_" + mode, field],
                atol=1e-7,
                rtol=0,
            )
    pair = pd.read_csv(OUT / "paired_statistics.csv", dtype={"phase": str})
    details = pd.read_parquet(OUT / "paired_months.parquet")
    assert (
        len(details) == 68 * len(pair)
        and pair.n.eq(68).all()
        and pair[
            ["bp", "lower", "upper", "strat_lower", "strat_upper", "drop3", "drop6"]
        ]
        .notna()
        .all()
        .all()
    )
    sealed = pd.read_csv(ROOT / cfg["sources"]["ep50_r1_paired_csv"])
    old = sealed.loc[
        sealed.comparison.eq("knn_band - knn_drift") & sealed.stage.eq("all")
    ].iloc[0]
    comp = pair.loc[pair.clock.eq("M2_20m")].iloc[0]
    for k in ["bp", "lower", "upper", "drop3"]:
        assert abs(comp[k] - old[k]) < 1e-8
    assert not pair.loc[pair.clock.isin(["M2_20m", "M2_5m"])].phase.ne("0").any()
    ladder = pd.read_csv(OUT / "M1/clock_closure.csv")
    assert len(ladder) == 12 and ladder.max_closure_error_bp.max() < 1e-10
    windows = pd.read_csv(OUT / "M2/drawdowns.csv")
    assert len(windows) == 36 * 3 * 2 and windows.mdd.between(0, 1).all()
    attrib = pd.read_csv(OUT / "M2/drawdown_attribution.csv")
    by = attrib.groupby(["book", "anchor", "window"])
    assert (
        np.max(np.abs(by.extra_depth_pp.first() - by.extra_depth_leg_pp.sum())) < 1e-10
    )
    assert (
        np.max(
            np.abs(
                attrib.extra_depth_leg_pp
                - attrib.pnl_rate_gap_depth_pp
                - attrib.weight_gap_depth_pp
            )
        )
        < 1e-10
    )
    intr = pd.read_csv(OUT / "M1/paired_open_close_months.csv", dtype={"phase": str})
    tc = (
        intr.assign(both=intr.overnight_bp + intr.daytime_bp)
        .groupby(["comparison", "mode", "phase", "month"])
        .both.sum()
    )
    matched = details.loc[
        details.component.eq("net") & details.comparison.isin(intr.comparison.unique())
    ].set_index(tc.index.names)
    paired_pnl_error = (matched.difference_bp - tc).abs().max()
    assert len(matched) == len(tc) and paired_pnl_error < 1e-7
    coh = pd.read_parquet(OUT / "M1/cohort_security_days.parquet")
    sel = pd.read_parquet(OUT / "M1/cohort_members.parquet")
    flags = pd.read_parquet(OUT / "M1/cohort_book_fills.parquet")
    assert not sel.duplicated(["entry_i", "sleeve", "phase", "j"]).any()
    assert np.allclose(
        sel.groupby(["entry_i", "sleeve", "phase"]).initial_weight.sum(), 1
    )
    assert (
        len(flags) == len(sel) * 12
        and not flags.duplicated(["i", "p", "phase", "j", "clock", "mode"]).any()
    )
    observed = coh.observation.eq("observed")
    assert coh.open_to_open.notna().equals(observed)
    bench = pd.read_parquet(OUT / "M1/cohort_benchmark_members.parquet")
    bench_keys = ["entry_i", "j"]
    assert not bench.duplicated(bench_keys).any()
    assert np.allclose(bench.groupby("entry_i").initial_weight.sum(), 1)
    assert sel.set_index(bench_keys).index.isin(bench.set_index(bench_keys).index).all()
    for component in ("intraday", "overnight", "open_to_open"):
        obs = coh.loc[observed]
        np.testing.assert_allclose(
            obs["excess_" + component],
            obs[component] - obs["benchmark_" + component],
            rtol=0,
            atol=1e-12,
        )
    assert (
        np.max(
            np.abs(
                (1 + coh.loc[observed, "intraday"])
                * (1 + coh.loc[observed, "overnight"])
                - 1
                - coh.loc[observed, "open_to_open"]
            )
        )
        < 1e-12
    )
    rejs = pd.read_csv(OUT / "M1/rejections.csv")
    assert (
        len(rejs) == 16
        and rejs.loc[rejs.clock.eq("C_2step_proxy"), "price_above_order_limit"]
        .eq(0)
        .all()
    )
    assert np.array_equal(
        rejs.rejected,
        rejs.session_untradable + rejs.upper_limit_lock + rejs.price_above_order_limit,
    )
    assert len(pd.read_csv(OUT / "S1/tariff_sensitivity.csv")) == 8
    verdicts = json.loads((OUT / "verdicts.json").read_text())
    for mode in MODES:
        x = verdicts[mode]["inputs"]
        for k in list(x):
            if k.startswith("phase_"):
                x[k] = {int(p): v for p, v in x[k].items()}
        assert (
            fc.evaluate_continuous_5m_verdict(**x)
            == verdicts[mode]["daily_proxy_verdict"]
        )
    assert verdicts["intraday_execution"] == cfg["decision"]["live_execution_status"]
    proof = json.loads((OUT / "F0/intraday_evidence.json").read_text())
    assert (
        proof["registered_tail_receipt_chains"] == 0
        and not proof["submission_to_broker"]
    )
    inp = pd.read_csv(OUT / "F0/input_hashes.csv")
    repo = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], cwd=ROOT, text=True
        ).strip()
    )
    for r in inp.itertuples():
        f = (repo if r.base == "repo" else Path.home()) / r.path
        assert verify.sha256_or_lfs_oid(f) == r.sha256, f
    result = dict(
        registered_entries=frozen,
        parent_entries=v1,
        prior_delivery_entries=delivery,
        input_hashes=len(inp),
        main_books=20,
        nextopen_books=4,
        tariff_books=8,
        reused_concentrated_books=reuse,
        concentrated_account_days=32 * 1391,
        continuous_parent_books=4,
        parent_account_days=4 * 1391,
        same_end_segment_days=1001,
        max_sleeve_money_error_CNY=audits.filter(regex="_error$").max().max(),
        share_error=audits.share_error.max(),
        max_monthly_ladder_closure_bp=ladder.max_closure_error_bp.max(),
        monthly_pairs=len(pair),
        fixed_cohort_stock_days=len(coh),
        observed_cohort_stock_days=int(observed.sum()),
        frozen_benchmark_member_rows=len(bench),
        reported_terminal_due_shares_across_close_books=int(due_qty),
        independent_clock_PnL_closure_bp=float(paired_pnl_error),
        status="verified",
    )
    jsonout(result, OUT / "validation.json")
    print(json.dumps(result, ensure_ascii=False, default=float))


def receipt(seal):
    marker = RUN / "delivery.sha256"
    files = sorted(
        p
        for p in RUN.rglob("*")
        if p.is_file()
        and p != marker
        and "__pycache__" not in p.parts
        and not p.suffix == ".pyc"
    )
    if seal:
        assert (RUN / "REPORT.md").is_file() and (OUT / "validation.json").is_file()
        marker.write_text(
            "".join(
                verify.sha256_or_lfs_oid(p) + "  " + str(p.relative_to(RUN)) + "\n"
                for p in files
            )
        )
    paths = {s.split(maxsplit=1)[1] for s in marker.read_text().splitlines()}
    assert paths == {str(p.relative_to(RUN)) for p in files}
    print(
        "delivery",
        verify.verify_manifest(marker, RUN),
        verify.sha256_or_lfs_oid(marker),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seal", action="store_true")
    parser.add_argument("--receipt", action="store_true")
    args = parser.parse_args()
    if args.seal or args.receipt:
        receipt(args.seal)
    else:
        validate()

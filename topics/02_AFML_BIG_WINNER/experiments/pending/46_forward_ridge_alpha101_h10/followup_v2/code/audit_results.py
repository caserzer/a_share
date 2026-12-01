from base import *
import hashlib, json


def d5():
    root = OUT / "D5"
    g = (
        pd.read_parquet(root / "statement_trial.parquet")
        .merge(pd.read_parquet(root / "dividend_trial.parquet"), validate="1:1")
        .merge(pd.read_parquet(root / "version_flags.parquet"), validate="1:1")
    )
    events = pd.read_parquet(root / "dividend_events.parquet")
    assert not events.query("verified").duplicated(["instrument", "ex", "hash"]).any()
    possible = []
    for sym, sub in g.groupby("instrument"):
        es = events[events.instrument == sym]
        for r in sub.itertuples():
            window = es[
                (es.ex <= r.signal_date)
                & (es.ex > r.signal_date - pd.DateOffset(years=1))
            ]
            possible.append(
                (sym, r.signal_date, len(window) > 0 and window.candidates.gt(0).all())
            )
    g = g.merge(
        pd.DataFrame(
            possible, columns=["instrument", "signal_date", "all_events_have_documents"]
        ),
        validate="1:1",
    )
    g["traced"] = (
        g.financial_possible
        & g.all_known
        & ~g.missing_first
        & ~g.out_of_catalogue_correction
    )
    g["documented_dividend_yield"] = g.documented_cash_12m / g.checked_cap
    g["tranche_ceiling"] = (
        g.all_events_have_documents & ~g.missing_first & ~g.out_of_catalogue_correction
    )
    assert (g.traced <= g.tranche_ceiling).all() and len(g) == 13064
    save("D5/pilot_stock_days.parquet", g)
    by = (
        g.groupby(g.signal_date.dt.to_period("M").astype(str))
        .agg(
            eligible=("traced", "size"),
            joint=("traced", "sum"),
            with_implementation_sources=("tranche_ceiling", "sum"),
        )
        .reset_index()
    )
    save("D5/month_coverage.csv", by)
    result = pd.DataFrame(
        [
            dict(
                year=2022,
                eligible=len(g),
                issuers=g.instrument.nunique(),
                catalogued=250,
                required_pdfs=1385,
                positive_events=len(events),
                verified_events=events.verified.sum(),
                income=g.earnings.notna().sum(),
                cap=g.checked_cap.notna().sum(),
                quality=g.quality.notna().sum(),
                financial_joint=g.financial_possible.sum(),
                dividend_joint=g.all_known.sum(),
                joint=g.traced.sum(),
                rate=g.traced.mean(),
                source_tranche_ceiling=g.tranche_ceiling.sum(),
                source_tranche_ceiling_rate=g.tranche_ceiling.mean(),
                outside_tranche=len(g) - g.tranche_ceiling.sum(),
                threshold=0.85,
                passed=g.traced.mean() >= 0.85,
            )
        ]
    )
    save("D5/joint_gate.csv", result)
    initial = pd.read_csv(root / "directory_stage.csv")
    initial["certified"] = int(g.traced.sum())
    initial["source_test_ceiling"] = int(g.tranche_ceiling.sum())
    initial["source_test_fraction"] = g.tranche_ceiling.mean()
    save("D5/catalogue_and_joint.csv", initial)
    save("D5/pilot.csv", result)


def supplements():
    d = pd.read_csv(OUT / "R2/coefficients.csv")
    d["sign"] = np.sign(d.coef)
    q = d[d.scale == "Nexp"].pivot(
        index=["quarter", "feature"],
        columns="model",
        values=["sign", "common_scale_coef", "mean_abs_contribution"],
    )
    for name in ["decay", "roll"]:
        q["sign_flip", name] = q["sign", name] != q["sign", "exp"]
        q["coefficient_change", name] = (
            q["common_scale_coef", name] - q["common_scale_coef", "exp"]
        )
    q.columns = ["_".join(c) for c in q.columns]
    changes = q.reset_index().merge(
        pd.read_csv(E42 / "scale/a4/results/feature_map.csv"), validate="m:1"
    )
    save("R2/common_scale_change.csv", changes)
    medium = changes[changes.family == "medium"]
    assert medium.feature.nunique() == 38
    save("R2/medium38.csv", medium)
    d = pd.read_parquet(OUT / "I2/heldout_budgets.parquet")
    z = pd.read_csv(OUT / "I2/heldout_coverage.csv")
    z["cap_cny"] = z.total_cap * 1e4
    z["valid_cap_fraction"] = z.V / z.U
    z["budget_source"] = "prior_free_float_shares_x_signal_close"
    save("I2/heldout_budget_source.csv", z)
    cm = pd.read_parquet(OUT / "I2/matching_capacity.parquet")
    by = cm.groupby(["track", "sector"])[
        [
            "k",
            "upper",
            "feasible",
            "actual_mean",
            "budget",
            "upper_budget",
            "feasible_budget",
            "actual_budget",
        ]
    ].sum()
    for name in ["upper", "feasible", "actual"]:
        by[name + "_capital_fraction"] = by[name + "_budget"] / by.budget
    save("I2/sector_funding.csv", by.reset_index())
    ex = pd.read_parquet(OUT / "M5/accounts.parquet")
    rows = []
    for (arm, st), g in ex.groupby(["arm", "stage"]):
        day = g.set_index("date")
        ret = day.nav.pct_change(fill_method=None)
        x = full_index().pct_change(fill_method=None).reindex(day.index)
        rel = day.nav / full_index().reindex(day.index)
        rows.append(
            (
                arm,
                st,
                len(day),
                day.nav.iloc[-1] - 1,
                ((ret - x).iloc[1:-1].mean() / (ret - x).iloc[1:-1].std())
                * np.sqrt(252),
                (rel.iloc[:-1] / rel.iloc[:-1].cummax() - 1).min(),
                day.fee.sum(),
            )
        )
    save(
        "M5/period_metrics.csv",
        pd.DataFrame(rows, columns="arm stage n net IR relative_MDD fee".split()),
    )
    tr = pd.read_parquet(OUT / "M4/daily.parquet")
    entries = []
    clocks = []
    for arm, grp in tr.groupby("arm"):
        g = grp.sort_values("date").reset_index(drop=True)
        starts = np.flatnonzero(
            (g.outstanding_open.abs() < 1e-10) & (g.outstanding_close.abs() >= 1e-10)
        )
        for j in starts:
            ends = np.flatnonzero((g.index > j) & (g.outstanding_close.abs() < 1e-10))
            k = ends[0] if len(ends) else len(g) - 1
            entries.append(
                (
                    arm,
                    g.date[j],
                    g.date[k],
                    k - j,
                    g.outstanding_close[j],
                    g.withheld.iloc[j + 1 : k + 1].sum(),
                    bool(len(ends)),
                )
            )
        for row in g[g.in_transit > 0].itertuples():
            ix = row.Index
            dest = 1 if row.outstanding_open > 0 else 0
            h = [10, 5][dest]
            for phase in range(h):
                when = ix + 1 + (phase - (ix + 1) % h) % h
                clocks.append(
                    (
                        arm,
                        row.date,
                        g.date[ix + 1] if ix + 1 < len(g) else pd.NaT,
                        dest,
                        phase,
                        row.in_transit / h,
                        g.date[when] if when < len(g) else pd.NaT,
                        when - ix,
                    )
                )
    save(
        "M4/transfer_completion.csv",
        pd.DataFrame(
            entries,
            columns="arm trigger ended sessions initial transfer ended_within_sample".split(),
        ),
    )
    save(
        "M4/arrival_clock.parquet",
        pd.DataFrame(
            clocks,
            columns="arm sent arrival recipient phase budget next_phase days_from_sent".split(),
        ),
    )


if __name__ == "__main__":
    d5()
    supplements()

"""Common-window controls, factorial contrasts, three-bucket and exposure accounts."""

from statistics51 import *
from accounting51 import bucket_attribution

PEAK, TROUGH = "2021-02-19", "2022-04-26"
PARENT = "M2_liq_5000000_drift"


def parent_daily():
    z = pd.read_parquet(
        EP50 / "followup_r1/results/daily_accounts.parquet",
        filters=[("book", "==", PARENT)],
    )
    return z.set_index(pd.to_datetime(z.date)).sort_index().assign(reserve_nav=0)


def common(d):
    return 1 - d.nav.loc[TROUGH] / d.nav.loc[PEAK]


def run():
    reference = parent_daily()
    rd = common(reference)
    benchmark_depth = 1 - benchmark().loc[TROUGH] / benchmark().loc[PEAK]
    cap = reference.stock_value.div(reference.nav).shift(1, fill_value=0)
    arms = list(band.diagnostic_arms())
    summaries, checks, exposures, whole, days, risk = [], [], [], [], [], []
    curves = {}
    for a in dict.fromkeys(a for _, a in arms):
        originals = {}
        for capped in (False, True):
            key = diagkey(a, capped)
            d = account(key)
            originals[capped] = d
            z = d.nav.iloc[:-1]
            g = d.loc[PEAK:TROUGH]
            depth = common(d)
            for stage, arm in arms:
                if arm == a:
                    summaries.append(
                        dict(
                            stage=stage,
                            key=key,
                            **a._asdict(),
                            capped=capped,
                            common_depth=depth,
                            extra_vs_parent=depth - rd,
                            benchmark_depth=benchmark_depth,
                            mean_common_stock=(g.stock_value / g.nav).mean(),
                        )
                    )
            for window, dd in [
                ("full", full_absolute_mdd(CAP, z, d.index[-1], d.nav.iloc[-1])),
                ("seg1", path_drawdown(z.loc[:"2025-02-28"])),
                ("seg2", path_drawdown(z.loc["2025-03-03":])),
                ("relative", path_drawdown(z / benchmark().reindex(z.index))),
            ]:
                risk.append(dict(key=key, window=window, **dd._asdict()))
            e = d[["i", "nav", "stock_value"]].assign(
                key=key, lagged_parent_weight=cap, actual_weight=d.stock_value / d.nav
            )
            e["gap"] = e.actual_weight - e.lagged_parent_weight
            if capped:
                e = e.join(ledger(key, "caps").set_index("i"), on="i")
            exposures.append(e)
            curves[key] = d.nav
        for label, can, ref in [
            ("original_minus_parent", originals[False], reference),
            ("capped_minus_parent", originals[True], reference),
            ("original_minus_capped", originals[False], originals[True]),
        ]:
            c, r = can.loc[PEAK:TROUGH], ref.loc[PEAK:TROUGH]
            w = bucket_attribution(c, r)
            z = bucket_attribution(c, r, daily=True)
            assert abs(w.extra_depth.sum() - (common(can) - common(ref))) < 1e-12
            np.testing.assert_allclose(
                w.extra_depth.to_numpy(),
                z.groupby(level="leg", sort=False).extra_depth.sum(),
                atol=1e-12,
            )
            info = dict(arm=diagkey(a, False).rsplit("/", 1)[0], contrast=label)
            whole.append(w.reset_index().assign(**info))
            days.append(z.reset_index().assign(**info))
        oc, cc = map(common, [originals[False], originals[True]])
        checks.append(
            dict(
                **a._asdict(),
                parent=rd,
                original=oc,
                capped=cc,
                original_minus_capped=oc - cc,
                capped_minus_parent=cc - rd,
                total=oc - rd,
                closure=(oc - cc) + (cc - rd) - (oc - rd),
            )
        )
    d = pd.DataFrame(summaries)
    d.to_csv(OUT / "diagnostic_results.csv", index=False)
    pd.DataFrame(checks).to_csv(OUT / "drawdown_bridge.csv", index=False)
    pd.DataFrame(risk).to_csv(OUT / "diagnostic_drawdowns.csv", index=False)
    pd.concat(exposures).rename_axis("date").reset_index().to_parquet(
        OUT / "exposure_gaps.parquet", index=False, compression="zstd"
    )
    pd.concat(whole).to_csv(OUT / "bucket_window.csv", index=False)
    pd.concat(days).to_parquet(
        OUT / "bucket_daily.parquet", index=False, compression="zstd"
    )
    pd.DataFrame(curves | {PARENT: reference.nav}).to_parquet(
        OUT / "diagnostic_equity.parquet"
    )
    effects = []
    for (clock, capped), g in d.groupby(["clock", "capped"]):
        for ph in (0, 1):
            x = (
                g[g.stage == "D1"]
                .set_index(["ridge_sleeves", "phase", "ridge_seats"])
                .common_depth.sort_index()
            )
            five, ten = x.loc[5, ph], x.loc[10, 0]
            e = dict(
                schedule_pool=five.pool_div_10 - ten.pool_div_10,
                schedule_15=five["15"] - ten["15"],
                seats_five=five["15"] - five.pool_div_10,
                seats_ten=ten["15"] - ten.pool_div_10,
            )
            e["interaction"] = e["schedule_15"] - e["schedule_pool"]
            y = g[(g.stage == "D2") & (g.phase == ph)].set_index("budget").common_depth
            e.update(
                h5_replaces_cash=y.R350_H150 - y.R350_cash150,
                ridge_scale_and_exposure=y.R500 - y.R350_cash150,
            )
            effects.append(dict(clock=clock, capped=capped, phase=ph, **e))
    pd.DataFrame(effects).to_csv(OUT / "diagnostic_contrasts.csv", index=False)
    native = pd.read_parquet(OUT / "F0/ep48_native/books/A/5000000/1/daily.parquet")
    native = native.set_index(pd.to_datetime(native.date))
    standard = account(
        diagkey(band.DiagnosticArm("raw_open", 10, "pool_div_10", 0, "R500"), False)
    )
    native[["nav", "stock_value", "cash"]].join(
        standard[["nav", "stock_value", "cash"]], rsuffix="_continuous"
    ).to_csv(OUT / "F0/native_vs_continuous.csv")
    end_i = int(native.i.iloc[-1])
    standard_key = diagkey(
        band.DiagnosticArm("raw_open", 10, "pool_div_10", 0, "R500"), False
    )
    custody = ledger(standard_key, "custody")
    t = custody[custody.i == end_i]
    m = load_market()
    open_stock = float(np.dot(t.shares + t.pending, m.op[end_i, t.j]))
    terminal_like = standard.loc[native.index[-1]]
    paid = ledger(standard_key, "actions")
    payments = float(paid[(paid.i == end_i) & (paid.kind == "payment")].value.sum())
    # Payments at close shift cash and receivable equally. Their combined NAV is unchanged.
    equivalent_open = terminal_like.cash + terminal_like.receivable + open_stock
    jsonwrite(
        OUT / "F0/old_endpoint.json",
        dict(
            native_common=common(native),
            standard_common=common(standard),
            standard_open_value=equivalent_open,
            standard_open_stock=open_stock,
            close_payments=payments,
            native_final=native.nav.iloc[-1],
            native_final_stock=native.stock_value.iloc[-1],
            continuous_close_same_date=standard.nav.loc[native.index[-1]],
            native_last_date=str(native.index[-1].date()),
        ),
    )


if __name__ == "__main__":
    run()

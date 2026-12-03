from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo
import json
import numpy as np
import pandas as pd
import yaml
from books50 import directory, matrix
from environment50 import OUT, ROOT, EP48, EP49, parent, contract as c, sys
from f0 import E46

sys.path.insert(0, str(E46 / "followup_v2/code"))
from base import full_index, monthly, contrasts  # noqa: E402

KEY = "capital spec clock phase segment variant".split()


def save(rows, name):
    pd.DataFrame(rows).to_csv(OUT / (name + ".csv"), index=False)


def risk(z):
    v = z.net - z.bench
    return dict(
        IR=np.sqrt(252) * v.mean() / v.std(),
        beta=z.net.cov(z.bench) / z.bench.var(),
        TE=np.sqrt(252) * v.std(),
    )


def run():
    bench = full_index()
    accounts, annual, months, paired, differences, phases, pooled = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    books = {}
    returns = defaultdict(list)
    for task in matrix():
        cap, spec, clock, p, seg, variant = task
        tags = dict(zip(KEY, task))
        path = directory(task)
        d = pd.read_parquet(path / "daily.parquet")
        o = pd.read_parquet(path / "orders.parquet")
        buy = (o.external.clip(lower=0) * o.price).groupby(o.i).sum()
        sell = (-o.external.clip(upper=0) * o.price).groupby(o.i).sum()
        d["buy"] = d.i.map(buy).fillna(0)
        d["sell"] = d.i.map(sell).fillna(0)
        strict = (
            d.iloc[:-1].set_index(pd.to_datetime(d.date.iloc[:-1])).assign(crossed=0)
        )
        z = pd.DataFrame(
            dict(
                net=strict.nav.pct_change(), bench=bench.loc[strict.index].pct_change()
            )
        )
        if seg:
            returns[(cap, spec, clock, p, variant)].append(z)
        accounts.append(
            tags
            | dict(
                days=len(d),
                end_nav=d.nav.iloc[-1],
                net=d.nav.iloc[-1] / cap - 1,
                fill=d.matched.sum() / d.plan.sum(),
                mean_cash=(d.cash / d.nav).mean(),
                min_rate=d.min_triggers.sum() / d.trades.sum(),
                trades=d.trades.sum(),
                fees=d.fee.sum(),
                buy=d.buy.sum(),
                sell=d.sell.sum(),
                **risk(z),
            )
        )
        mo = monthly(strict, parent.DAYS).reset_index()
        assert len(mo) == {0: 68, 1: 49, 2: 18}[seg]
        months.append(mo.assign(**tags))
        books[task] = mo.set_index("month").net
        for year, group in z.groupby(z.index.year):
            rr = group.net.copy()
            if pd.isna(rr.iloc[0]):
                rr.iloc[0] = strict.nav.iloc[0] / cap - 1
            nav = np.r_[1, (1 + rr).cumprod()]
            both = group.dropna()
            annual.append(
                tags
                | dict(
                    year=year,
                    net=nav[-1] - 1,
                    MDD=min(nav / np.maximum.accumulate(nav) - 1),
                    benchmark=(1 + both.bench).prod() - 1,
                    excess=(1 + both.net).prod() - (1 + both.bench).prod(),
                )
            )
    acc = pd.DataFrame(accounts)
    for key, parts in returns.items():
        assert len(parts) == 2
        pooled.append(
            dict(zip(["capital", "spec", "clock", "phase", "variant"], key))
            | risk(pd.concat(parts))
        )
    for key, g in acc.query("segment!=0 and variant=='base'").groupby(
        ["capital", "spec", "clock", "segment"]
    ):
        for metric in ["net", "fill", "mean_cash", "min_rate", "beta", "IR"]:
            phases.append(
                dict(zip(["capital", "spec", "clock", "segment"], key))
                | dict(
                    metric=metric,
                    n_phases=len(g),
                    low=g[metric].min(),
                    high=g[metric].max(),
                    span=g[metric].max() - g[metric].min(),
                    min_phase=g.loc[g[metric].idxmin(), "phase"],
                    max_phase=g.loc[g[metric].idxmax(), "phase"],
                )
            )
    ref = pd.read_csv(EP49 / "execution_r1/results/months.csv").query(
        "arm=='M2_liq' and variant=='base'"
    )
    for (cap, seg), g in ref.groupby(["capital", "segment"]):
        books[cap, "M2_liq", "raw_open", 0, seg, "base"] = g.set_index("month").net

    def contrast(cap, label, parts, segments=(1, 2), phase=0):
        series = []
        for seg in segments:
            frame = pd.concat(
                {k: books[k[:4] + (seg, k[4])] for _, k in parts}, axis=1, join="outer"
            )
            assert (
                frame.notna().all().all() and len(frame) == {1: 49, 2: 18, 0: 68}[seg]
            )
            delta = sum(w * frame[k] for w, k in parts)
            series.append(delta.rename("delta").reset_index().assign(stage=seg))
        grid = pd.concat(series, ignore_index=True)
        paired.extend(
            dict(capital=cap, phase=phase, **r) for r in contrasts(label, grid)
        )
        differences.append(grid.assign(capital=cap, phase=phase, comparison=label))
        if segments == (0,):
            # Supplemental stratification preserves all 68 continuous months and disallows
            # a three-month block across the March 2025 boundary.
            strat = grid.assign(stage=np.where(grid.month < "2025-03", 1, 2))
            tag = label + " (continuous, stratified)"
            paired.extend(
                dict(capital=cap, phase=phase, **r) for r in contrasts(tag, strat)
            )
            differences.append(strat.assign(capital=cap, phase=phase, comparison=tag))

    for cap, spec in [(2000000, "C2_sub"), (5000000, "C5_scaled_nosub")]:

        def key(clock, s=spec, p=0, v="base"):
            return (cap, s, clock, p, v)

        for left, right in [
            ("sealed_sell_downlim", "sealed_pclose"),
            ("sealed_both_wide", "sealed_sell_downlim"),
            ("D_close", "D_close_no_reuse"),
            ("D_close_no_reuse", "sealed_both_wide"),
            ("raw_open", "D_close"),
            ("D_close", "D_nextopen"),
        ]:
            contrast(cap, left + " - " + right, [(1, key(left)), (-1, key(right))])
        for clock in ["raw_open", "D_close", "D_nextopen"]:
            for other in (cap, 20000000):
                contrast(
                    cap,
                    clock + " - M2_" + str(other),
                    [(1, key(clock)), (-1, (other, "M2_liq", "raw_open", 0, "base"))],
                )
            contrast(
                cap,
                clock + " tariff - base",
                [(1, key(clock, v="tariff")), (-1, key(clock))],
            )
            contrast(
                cap,
                clock + " band - drift",
                [(1, key(clock, v="band")), (-1, key(clock))],
                (0,),
            )
            contrast(
                cap,
                clock + " continuous tariff - base",
                [(1, key(clock, v="tariff")), (-1, key(clock))],
                (0,),
            )
        if cap == 5000000:
            for p in (0, 1):

                def cell(s):
                    return key("raw_open", s, p)

                for a, b in [
                    ("C5_scaled_sub", "C5_scaled_nosub"),
                    ("C5_legacy45_sub", "C5_legacy45_nosub"),
                    ("C5_scaled_sub", "C5_legacy45_sub"),
                    ("C5_scaled_nosub", "C5_legacy45_nosub"),
                ]:
                    contrast(cap, a + " - " + b, [(1, cell(a)), (-1, cell(b))], phase=p)
                contrast(
                    cap,
                    "sub x scaled interaction",
                    [
                        (1, cell("C5_scaled_sub")),
                        (-1, cell("C5_scaled_nosub")),
                        (-1, cell("C5_legacy45_sub")),
                        (1, cell("C5_legacy45_nosub")),
                    ],
                    phase=p,
                )
        else:
            for p in range(5):
                contrast(
                    cap,
                    "C2_sub - C2_nosub",
                    [(1, key("raw_open", p=p)), (-1, key("raw_open", "C2_nosub", p))],
                    phase=p,
                )
            for s in ["C5_k12_5_sub", "C5_scaled_sub"]:
                for p in range(2):
                    contrast(
                        cap,
                        s + " - C2_sub (same phase index)",
                        [(1, key("raw_open", s, p)), (-1, key("raw_open", p=p))],
                        phase=p,
                    )
                contrast(
                    cap,
                    s + " - C2_sub (phase mean)",
                    [(0.5, key("raw_open", s, p)) for p in range(2)]
                    + [(-0.2, key("raw_open", p=p)) for p in range(5)],
                    phase=-1,
                )
    p2stats = []
    for name, source in [
        ("knn_band", EP48 / "followup_r1/results/R1_2/M2_liq_band/daily.parquet"),
        ("knn_drift", EP48 / "followup_r1/results/R1_2/M2_liq_drift/daily.parquet"),
        ("staticQ_band", OUT / "P2/static_band_daily.parquet"),
    ]:
        d = pd.read_parquet(source)
        strict = (
            d.iloc[:-1].set_index(pd.to_datetime(d.date.iloc[:-1])).assign(crossed=0)
        )
        z = pd.DataFrame(
            dict(
                net=strict.nav.pct_change(), bench=bench.loc[strict.index].pct_change()
            )
        )
        p2stats.append(
            dict(
                book=name,
                days=len(d),
                end_nav=d.nav.iloc[-1],
                net=d.nav.iloc[-1] / 20000000 - 1,
                fees=d.fee.sum(),
                **risk(z),
            )
        )
        mo = monthly(strict, parent.DAYS).reset_index()
        assert len(mo) == 68
        books[20000000, name, "raw_open", 0, 0, "base"] = mo.set_index("month").net
        months.append(
            mo.assign(
                capital=20000000,
                spec=name,
                clock="raw_open",
                phase=0,
                segment=0,
                variant="base",
            )
        )
    for b in ["staticQ_band", "knn_drift"]:
        contrast(
            20000000,
            "knn_band - " + b,
            [
                (1, (20000000, "knn_band", "raw_open", 0, "base")),
                (-1, (20000000, b, "raw_open", 0, "base")),
            ],
            (0,),
        )
    save(p2stats, "P2/historical_summary")
    save(accounts, "accounts")
    save(pooled, "risk_all")
    save(annual, "annual")
    save(pd.concat(months), "months")
    save(paired, "paired_statistics")
    save(pd.concat(differences), "paired_months")
    save(phases, "phase_summary")
    inventory = json.loads((OUT / "F0_source_inventory.json").read_text())
    assert (
        not inventory["candidates"]
        and not inventory["unreadable"]
        and json.loads((OUT / "F0_parity.json").read_text())["status"] == "pass"
    )
    verdicts = {}
    for cap in [2000000, 5000000]:
        metrics = dict(
            self_financing_ok=None,
            continuous_accounting_ok=None,
            phase_fill_rates={},
            mean_cash_segments=None,
            min_comm_rates=None,
            paired_mean_vs_same_tier_bp=None,
            active_ir_all=None,
            ep48_same_tier_active_ir=None,
            paired_mean_vs_20m_bp=None,
            ci95_lower_vs_20m_bp=None,
            realized_betas=None,
        )
        verdicts[cap] = c.evaluate_tier_verdict(
            capital_cny=cap,
            intraday_source_ready=False,
            baseline_replay_ok=True,
            **metrics,
        )
    (OUT / "verdicts.json").write_text(json.dumps(verdicts, indent=2))
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())["P2"]
    trio = [
        c.ShadowBookSpec(capital_cny=cfg["capital_CNY"], **book)
        for book in cfg["books"]
    ]
    assert c.validate_shadow_trio(trio)
    receipt = json.loads((OUT / "P2/acceptance.json").read_text())
    import gzip
    import hashlib
    from datetime import time

    calendar_file = next(
        E46.glob("execution_r2/forward/input_checks/2026-11-30/trade_cal-*.json.gz")
    )
    calendar_data = json.load(gzip.open(calendar_file, "rt"))["data"]
    sessions = sorted(
        datetime.strptime(day, "%Y%m%d").date()
        for ex, day, opened in calendar_data["items"]
        if ex == "SSE" and opened
    )
    zone = ZoneInfo("Asia/Shanghai")
    accepted = datetime.fromisoformat(receipt["accepted_at"])
    first_possible = next(
        day for day in sessions if datetime.combine(day, time(15), zone) > accepted
    )
    next_day = sessions[sessions.index(first_possible) + 1]
    statefile = OUT / "P2/prospective_status.json"
    asof = (
        datetime.fromisoformat(json.loads(statefile.read_text())["as_of"])
        if statefile.exists()
        else datetime.now(zone)
    )
    # This report is an as-of snapshot before the first eligible signal close.
    assert asof < datetime.combine(first_possible, time(15), zone)
    assert (
        c.first_prospective_signal(
            sessions,
            accepted,
            {},
            accepted_manifest_sha256=receipt["registration_sha256"],
        )
        is None
    )
    state = dict(
        as_of=asof.isoformat(),
        status="pending_first_timely_common_signal",
        books=cfg["books"],
        eligible_sealed_signals=0,
        orders=0,
        initial_cash_per_book=cfg["capital_CNY"],
        initial_sleeve_cash=cfg["initial_sleeve_cash_CNY"],
        initial_shares=0,
        first_possible_close=datetime.combine(
            first_possible, time(15), zone
        ).isoformat(),
        seal_before=datetime.combine(next_day, time(9, 15), zone).isoformat(),
        calendar_sha256=hashlib.sha256(calendar_file.read_bytes()).hexdigest(),
        calendar_source=str(calendar_file.relative_to(E46.parent.parent.parent)),
    )
    (OUT / "P2/prospective_status.json").write_text(json.dumps(state, indent=2))


if __name__ == "__main__":
    run()

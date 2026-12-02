"""Aggregate all registered books on the EP48 risk calendar; apply the frozen decision code."""

import json
import sys
import numpy as np
import pandas as pd
from inputs49 import OUT, PARENT, parent, contract
from run49 import matrix
from f0 import E46
from paths47 import PRIVATE

sys.path.insert(0, str(E46 / "followup_v2/code"))
from base import full_index, monthly, contrasts

KEY = ["arm", "capital", "variant", "phase"]
TAGS = KEY + ["segment"]


def save(rows, name):
    pd.DataFrame(rows).to_csv(OUT / (name + ".csv"), index=False)


def run():
    bench = full_index()
    acc = []
    risk = []
    months = []
    annual = []
    attribution = []
    combo = []
    effects = []
    susp = pd.read_parquet(PRIVATE / "suspensions/daily.parquet")
    susp = susp.loc[
        susp.suspend_type.eq("S")
        & (susp.suspend_timing.isna() | susp.suspend_timing.eq(""))
    ]
    symbols = pd.read_csv(OUT / "symbols.csv").set_index("instrument").j
    codes = susp.ts_code.str[-2:] + susp.ts_code.str[:6]
    susp_keys = set(
        zip(
            parent.DAYS.get_indexer(pd.to_datetime(susp.trade_date)), codes.map(symbols)
        )
    )
    specs = list(matrix()) + [
        ("M2_liq", c, s, 0, "base")
        for c in (2_000_000, 5_000_000, 20_000_000)
        for s in (1, 2)
    ]
    for arm, cap, seg, phase, variant in specs:
        tags = dict(arm=arm, capital=cap, segment=seg, phase=phase, variant=variant)
        base = arm == "M2_liq" and variant == "base"
        p = (
            OUT / "books" / arm / str(cap) / str(seg)
            if base
            else OUT / "arms" / arm / str(cap) / variant / str(phase) / str(seg)
        )
        info = json.loads((p / "status.json").read_text())
        assert info["expected"] == info["days"] and info["status"] == "complete"

        def read(k):
            return pd.read_parquet(p / (k + ".parquet"))

        d = read("daily").set_index("i")
        o = read("orders")
        at = read("allocations")
        amount = d.buy.sum() + d.sell.sum()
        fees = d.fee.sum()
        skipped = 0
        candidate_count = 0
        empty = 0
        empty_plan = 0.0
        if not base:
            skipped = len(read("skipped"))
            sels = read("selections")
            custody = read("custody")
            held = custody.loc[custody.shares > 0, ["i", "phase", "j"]].assign(
                i=lambda x: x.i + 1, incumbent=True
            )
            cand = sels.merge(held, on=["i", "phase", "j"], how="left", validate="1:1")
            candidate_count = skipped + cand.incumbent.isna().sum()
            emptytab = read("empty")
            empty = emptytab["count"].sum()
            empty_plan = emptytab.plan.sum()
            cs = read("constraints")
            if len(cs):
                is_susp = np.array([(i, j) in susp_keys for i, j in zip(cs.i, cs.j)])
                cs.loc[is_susp & (cs.cause == "direction_block"), "cause"] = (
                    "suspension"
                )
                for reason in (
                    "reserve_buy_trim",
                    "limit",
                    "suspension",
                    "direction_block",
                    "action_cancel",
                    "internal_action_cancel",
                    "internal_cross_cancel",
                ):
                    part = cs.loc[cs.cause == reason]
                    attribution.append(
                        dict(
                            **tags,
                            cause=reason,
                            security_auctions=len(part),
                            gross_cny=part.amount.sum(),
                        )
                    )
            if arm.endswith("full") or arm.endswith("sealed"):
                effects.append(
                    dict(
                        **tags,
                        open_count=len(o),
                        base_net_cny=(o.base_external * o.price).sum(),
                        full_net_cny=(o.external * o.price).sum(),
                        base_gross_cny=(o.base_external.abs() * o.price).sum(),
                        full_gross_cny=(o.external.abs() * o.price).sum(),
                        base_fee=o.base_fee.sum(),
                        full_fee=fees,
                        signed_offplan_delta=o.topup_offplan_delta.sum(),
                        positive_offplan_delta=o.topup_offplan_delta.clip(
                            lower=0
                        ).sum(),
                        negative_offplan_delta=o.topup_offplan_delta.clip(
                            upper=0
                        ).sum(),
                        changed_auctions=(o.external != o.base_external).sum(),
                    )
                )
        if (base or arm.startswith("C2")) and variant == "base" and phase == 0:
            # Fixed realized sleeve flows; compute fee comparison at identical quantities.
            mv = at.merge(o[["i", "j", "price"]], on=["i", "j"], validate="m:1")
            mv = mv.loc[mv.flow.ne(0)].copy()
            split = 10 if base else 2
            mv["leg"] = np.where(mv.phase < split, "ridge", "h5")
            by = mv.groupby(["i", "j", "price", "leg"]).flow.sum().unstack(fill_value=0)
            r, h = by.ridge, by.h5
            rate = 0.0003
            clock = parent.DAYS[by.index.get_level_values("i")]
            price = by.index.get_level_values("price")

            def fee_for(q):
                val = abs(q) * price

                def rnd(x):
                    return np.floor(x * 100 + 0.500000001) / 100

                return np.where(
                    q != 0,
                    np.maximum(5.0, rnd(val * rate))
                    + rnd(val * np.where(clock < "2022-04-29", 0.00002, 0.00001))
                    + np.where(
                        q < 0,
                        rnd(val * np.where(clock < "2023-08-28", 0.001, 0.0005)),
                        0.0,
                    ),
                    0,
                )

            for label, mask in [
                ("same", r * h > 0),
                ("opposing", r * h < 0),
                ("one_leg", r * h == 0),
            ]:
                saved = (fee_for(r) + fee_for(h) - fee_for(r + h))[mask].sum()
                combo.append(
                    dict(
                        **tags,
                        direction=label,
                        auctions=mask.sum(),
                        external_shares=(r + h)[mask].abs().sum(),
                        crossed_shares=np.minimum(abs(r), abs(h))[mask].sum()
                        if label == "opposing"
                        else 0,
                        fees_pooled=fee_for(r + h)[mask].sum(),
                        fee_difference_fixed_flows=saved,
                    )
                )
        net = d.nav.iloc[-1] / cap - 1
        row = dict(
            **tags,
            days=len(d),
            end_nav=d.nav.iloc[-1],
            net=net,
            fill=d.matched.sum() / d.plan.sum(),
            tradable_fill=d.matched.sum() / d.tradable.sum(),
            mean_cash=(d.cash / d.nav).mean(),
            min_rate=d.min_triggers.sum() / d.trades.sum(),
            fees=fees,
            fee_bp=fees / amount * 1e4,
            planned=d.plan.sum(),
            matched=d.matched.sum(),
            selected_unaffordable=skipped,
            sub_rate=skipped / candidate_count if candidate_count else np.nan,
            empty_seats=empty,
            empty_plan=empty_plan,
            end_stock=d.stock_value.iloc[-1],
            end_receivable=d.receivable.iloc[-1],
            mean_holdings=d.positions.mean(),
        )
        acc.append(row)
        strict = (
            d.iloc[:-1].set_index(pd.to_datetime(d.date.iloc[:-1])).assign(crossed=0)
        )
        mo = monthly(strict, parent.DAYS).reset_index()
        assert len(mo) == {1: 49, 2: 18, 0: 68}[seg]
        months.append(mo.assign(**tags))
        index = bench.reindex(strict.index)
        assert index.notna().all()
        ret = pd.DataFrame(
            dict(account=strict.nav.pct_change(), benchmark=index.pct_change())
        )
        ret["active"] = ret.account - ret.benchmark
        risk.append(ret.assign(**tags))
        for year, g in ret.groupby(ret.index.year):
            rr = g.account.copy()
            if pd.isna(rr.iloc[0]):
                rr.iloc[0] = strict.nav.loc[rr.index[0]] / cap - 1
            nav = np.r_[1.0, (1 + rr).cumprod()]
            z = g.dropna()
            annual.append(
                dict(
                    **tags,
                    year=year,
                    net=nav[-1] - 1,
                    benchmark=(1 + z.benchmark).prod() - 1,
                    comparable_excess=(1 + z.account).prod() - (1 + z.benchmark).prod(),
                    MDD=min(nav / np.maximum.accumulate(nav) - 1),
                )
            )

    def metrics(g):
        return pd.Series(
            dict(
                active_IR=g.active.mean() / g.active.std() * np.sqrt(252),
                TE=g.active.std() * np.sqrt(252),
                beta=g.account.cov(g.benchmark) / g.benchmark.var(),
            )
        )

    risk = pd.concat(risk)
    tables = [
        risk.groupby(TAGS)[["account", "active", "benchmark"]]
        .apply(metrics)
        .reset_index()
    ]
    tables.append(
        risk.loc[risk.segment != 0]
        .groupby(KEY)[["account", "active", "benchmark"]]
        .apply(metrics)
        .reset_index()
        .assign(segment=-1)
    )
    risk = pd.concat(tables, ignore_index=True)
    mo = pd.concat(months, ignore_index=True)
    acc = pd.DataFrame(acc).merge(risk, on=TAGS, validate="1:1")
    save(acc, "accounts")
    save(risk, "risk")
    save(mo, "months")
    save(annual, "annual")
    save(attribution, "execution_constraints")
    save(effects, "same_state_topup")
    save(combo, "cross_leg")
    comp = []
    deltas = []

    def compare(
        label,
        cap,
        arm,
        ref,
        other_cap=None,
        variant="base",
        ref_variant="base",
        phase=0,
        continuous=False,
    ):
        c2 = cap if other_cap is None else other_cap

        def pick(a, c, v, p):
            frame = mo[
                (mo.arm == a) & (mo.capital == c) & (mo.variant == v) & (mo.phase == p)
            ]
            return frame[["segment", "month", "net"]]

        grid = pick(arm, cap, variant, phase).merge(
            pick(ref, c2, ref_variant, 0),
            on=["segment", "month"],
            validate="1:1",
            suffixes=("_test", "_ref"),
        )
        assert len(grid) == (68 if continuous else 67)
        grid = grid.rename(columns={"segment": "stage"}).assign(
            delta=lambda x: x.net_test - x.net_ref
        )
        comp.extend(dict(capital=cap, **r) for r in contrasts(label, grid))
        deltas.append(grid.assign(comparison=label, capital=cap))

    verdicts = []
    phase_stats = []
    steps = []
    audit = pd.read_csv(OUT / "accounting_audit.csv")
    for cap, main in [(2000000, "C2_full"), (5000000, "C5_full")]:

        def subset(a, cap=cap, phase=0, variant="base"):
            return acc[
                (acc.arm == a)
                & (acc.capital == cap)
                & (acc.phase == phase)
                & (acc.variant == variant)
            ].sort_values("segment")

        def ir(a, c):
            return risk[
                (risk.arm == a)
                & (risk.capital == c)
                & (risk.variant == "base")
                & (risk.phase == 0)
                & (risk.segment == -1)
            ].active_IR.item()

        def diff(label, arm, ref, variant="base", ref_variant="base"):
            compare(label, cap, arm, ref, variant=variant, ref_variant=ref_variant)
            current = subset(arm, variant=variant).set_index("segment")
            control = subset(ref, variant=ref_variant).set_index("segment")
            for seg in (1, 2):
                steps.append(
                    dict(
                        capital=cap,
                        segment=seg,
                        comparison=label,
                        **{
                            k: current.at[seg, k] - control.at[seg, k]
                            for k in (
                                "fill",
                                "mean_cash",
                                "min_rate",
                                "net",
                                "beta",
                                "active_IR",
                                "TE",
                                "fees",
                                "fee_bp",
                                "sub_rate",
                            )
                        },
                    )
                )

        for arch in ("C2", "C5"):
            arm = arch + "_full"
            for x, y in [
                ("raw", "M2_liq"),
                ("sub", "raw"),
                ("sealed", "sub"),
                ("full", "sealed"),
            ]:
                left = arch + "_" + x
                right = y if y == "M2_liq" else arch + "_" + y
                diff(left + "-" + right, left, right)
            for variant in ("tariff", "cap15", "cap25"):
                diff(arm + "_" + variant + "-base", arm, arm, variant)
            ph = acc[(acc.arm == arm) & (acc.capital == cap) & (acc.variant == "base")]
            for seg, group in ph.groupby("segment"):
                assert set(group.phase) == set(range(5 if arch == "C2" else 2))
                for k in ["fill", "net", "mean_cash", "min_rate", "beta", "active_IR"]:
                    phase_stats.append(
                        dict(
                            capital=cap,
                            arm=arm,
                            segment=seg,
                            metric=k,
                            mean=group[k].mean(),
                            min=group[k].min(),
                            max=group[k].max(),
                            span=group[k].max() - group[k].min(),
                            min_phase=group.at[group[k].idxmin(), "phase"],
                            max_phase=group.at[group[k].idxmax(), "phase"],
                        )
                    )
        diff("C2_full-B_conc_full", "C2_full", "B_conc_full")
        diff("M2_liq_tariff-base", "M2_liq", "M2_liq", "tariff")
        compare(
            "band-drift",
            cap,
            main,
            main,
            variant="band",
            ref_variant="drift",
            continuous=True,
        )
        compare("main-same", cap, main, "M2_liq")
        compare("main-20m", cap, main, "M2_liq", other_cap=20000000)
        pairs = {
            r["comparison"]: r
            for r in comp
            if r["capital"] == cap and r["stage"] == "all"
        }
        rows = subset(main)
        anc = subset("M2_liq", 20000000)
        phs = {
            i: tuple(subset(main, phase=i).fill)
            for i in range(5 if cap == 2000000 else 2)
        }
        aud = audit[(audit.arm == main) & (audit.capital == cap) & (audit.phase == 0)]
        self_ok = aud.loc[aud.variant == "base", "days"].sum() == 1392
        cont_ok = aud.loc[aud.variant == "drift", "days"].sum() == 1391
        args = dict(
            capital_cny=cap,
            self_financing_ok=bool(self_ok),
            continuous_accounting_ok=bool(cont_ok),
            phase_fill_rates=phs,
            mean_cash_segments=tuple(rows.mean_cash),
            min_comm_rates=tuple(rows.min_rate),
            paired_mean_vs_same_tier_bp=pairs["main-same"]["bp"],
            active_ir_all=ir(main, cap),
            ep48_same_tier_active_ir=ir("M2_liq", cap),
            paired_mean_vs_20m_bp=pairs["main-20m"]["bp"],
            ci95_lower_vs_20m_bp=pairs["main-20m"]["lower"],
            realized_betas=tuple(rows.beta),
            anchor_20m_betas=tuple(anc.beta),
        )
        verdict = contract.evaluate_tier_verdict(**args)
        gates = [
            bool(self_ok and cont_ok),
            all(min(v) >= 0.9 for v in phs.values()),
            bool(
                rows.mean_cash.max() <= 0.1
                and rows.min_rate.max() < (0.35 if cap == 2000000 else 0.25)
            ),
            bool(
                args["paired_mean_vs_same_tier_bp"] >= 0
                and ir(main, cap) > ir("M2_liq", cap)
            ),
            bool(
                args["paired_mean_vs_20m_bp"] >= -10
                and args["ci95_lower_vs_20m_bp"] > -30
                and np.max(abs(rows.beta.to_numpy() - anc.beta.to_numpy())) <= 0.1
            ),
        ]
        verdicts.append(dict(arm=main, verdict=verdict, gates=gates, **args))
    save(comp, "paired_statistics")
    save(pd.concat(deltas), "paired_months")
    save(steps, "step_differences")
    save(phase_stats, "phase_summary")
    (OUT / "verdicts.json").write_text(
        json.dumps(verdicts, indent=2, allow_nan=False) + "\n"
    )
    # Exact agreement of benchmark, month calendar and primary risk anchors.
    ref = pd.read_csv(PARENT / "execution_r2/results/risk.csv")
    for cap in (2000000, 5000000, 20000000):
        for seg in (1, 2, -1):
            actual = risk[
                (risk.arm == "M2_liq")
                & (risk.variant == "base")
                & (risk.capital == cap)
                & (risk.segment == seg)
            ]
            expected = ref[
                (ref.arm == "M2_liq")
                & (ref.capital == cap)
                & (ref.segment == ("all" if seg == -1 else str(seg)))
            ]
            np.testing.assert_allclose(
                actual[["active_IR", "TE", "beta"]],
                expected[["active_IR", "TE", "beta"]],
                rtol=0,
                atol=1e-11,
            )
    print(len(acc), "books;", [(x["capital_cny"], x["verdict"]) for x in verdicts])


if __name__ == "__main__":
    run()

"""Recheck daily execution clocks, budgets, delivery completeness and frozen input parity."""

import json
import re
from pathlib import Path
import numpy as np
import pandas as pd
from environment50 import ROOT, OUT, EP48, EP49, verify
from books50 import matrix, directory, load_market


def validate_clocks(task, market):
    cap, spec, clock, phase, segment, variant = task
    path = directory(task)
    orders = pd.read_parquet(path / "orders.parquet")
    budgets = pd.read_parquet(path / "budgets.parquet")
    tickets = pd.read_parquet(path / "sealed_tickets.parquet")
    if len(budgets):
        assert (
            budgets.reserved_cents.ge(0).all()
            and budgets.reserved_cents.le(budgets.budget_cents).all()
        )
        expected = (
            np.minimum(budgets.before_budget_cents, budgets.confirmed_cents)
            if clock == "D_close_no_reuse"
            else budgets.confirmed_cents
        )
        np.testing.assert_array_equal(budgets.budget_cents, expected)
        delay = int(clock == "D_nextopen" or clock.startswith("sealed"))
        assert (budgets.i - budgets.freeze_i == delay).all()
    if clock.startswith("sealed"):
        t = tickets
        assert (t.freeze_i + 1 == t.i).all()
        prior = np.rint(market.cl[t.freeze_i, t.j] * 100).astype(int)
        down = np.rint(market.down[t.i, t.j] * 100)
        up = np.rint(market.up[t.i, t.j] * 100)
        np.testing.assert_array_equal(
            t.sell_limit_cents, prior if clock == "sealed_pclose" else down
        )
        np.testing.assert_array_equal(
            t.buy_limit_cents,
            np.minimum(up, (prior * 103 + 50) // 100)
            if clock == "sealed_both_wide"
            else prior,
        )
        fills = t.merge(
            orders[["i", "j", "price", "external"]],
            on=["i", "j"],
            how="left",
            validate="1:1",
        )
        external = fills.external.fillna(0)
        submitted = fills.submitted.map(sum)
        assert ((external == submitted) | (external == 0)).all()
        buy = fills[external > 0]
        sell = fills[external < 0]
        assert (buy.price * 100 <= buy.buy_limit_cents + 1e-7).all()
        assert (sell.price * 100 >= sell.sell_limit_cents - 1e-7).all()
    elif clock != "raw_open":
        delayed = clock == "D_nextopen"
        buys = orders[orders.clock == ("buy_nextopen" if delayed else "buy_close")]
        bi, bj = buys.i, buys.j
        source = market.cl[bi - 1, bj] if delayed else market.op[bi, bj]
        np.testing.assert_allclose(
            buys.reference, np.rint(source * 100) / 100, atol=1e-8, rtol=0
        )
        priced = buys[buys.submitted > 0]
        expected = np.minimum(
            np.rint(market.up[priced.i, priced.j] * 100),
            (np.rint(priced.reference * 100) * (103 if delayed else 105) + 50) // 100,
        )
        np.testing.assert_array_equal(priced.limit_cents, expected)
        can = (
            market.buy[priced.i, priced.j]
            if delayed
            else (market.buy[priced.i, priced.j] | market.sell[priced.i, priced.j])
            & (market.cl[priced.i, priced.j] < market.up[priced.i, priced.j] - 1e-6)
        )
        auction = (market.op if delayed else market.cl)[priced.i, priced.j]
        np.testing.assert_array_equal(
            priced.external,
            np.where(
                can & (np.rint(auction * 100) <= priced.limit_cents),
                priced.submitted,
                0,
            ),
        )
        sellers = orders[orders.clock == "sell_open"]
        np.testing.assert_allclose(
            sellers.reference, market.cl[sellers.i - 1, sellers.j], atol=1e-8, rtol=0
        )
        assert (orders.external.abs() <= orders.plan + 1e-8).all()
    executed = orders.loc[orders.external.ne(0)]
    close = executed.clock == "buy_close"
    ref_px = np.where(
        close, market.cl[executed.i, executed.j], market.op[executed.i, executed.j]
    )
    np.testing.assert_allclose(ref_px, executed.price, atol=1e-8, rtol=0)
    return dict(
        capital=cap,
        spec=spec,
        clock=clock,
        phase=phase,
        segment=segment,
        variant=variant,
        order_rows=len(orders),
        frozen_budgets=len(budgets),
        sealed_tickets=len(tickets),
        status="passed",
    )


def run():
    verify.verify_baseline_replay(OUT)
    dependencies = {}
    for path in (EP48 / "execution_r2", EP48 / "followup_r1", EP49 / "execution_r1"):
        dependencies[str(path.relative_to(ROOT.parent))] = verify.verify(
            path / "delivery.sha256", path
        )
    summaries = []
    for cap in (2000000, 5000000, 20000000):
        for seg in (1, 2):
            rel = Path("books/M2_liq") / str(cap) / str(seg)

            def tables(name, idx):
                return [
                    pd.read_parquet(p / rel / (name + ".parquet"))
                    .set_index(idx)
                    .sort_index()
                    for p in [OUT, EP48 / "execution_r2/results"]
                ]

            d, r = tables("daily", ["i", "date"])
            o, q = tables("orders", ["i", "j"])
            cols = "nav cash receivable stock_value fee plan matched unpriced".split()
            summaries.append(
                dict(
                    capital=cap,
                    segment=seg,
                    days=len(d),
                    order_rows=len(o),
                    max_daily_error_cny=(d[cols] - r[cols]).abs().max().max(),
                    max_external_share_error=(o.external - q.external).abs().max(),
                )
            )
    pd.DataFrame(summaries).to_csv(OUT / "F0_parity_by_book.csv", index=False)
    market = load_market()
    tasks = list(matrix())
    assert len(tasks) == len(set(tasks)) == 120
    audit = pd.read_csv(OUT / "accounting_audit.csv")
    clocks = pd.DataFrame([validate_clocks(t, market) for t in tasks])
    clocks.to_csv(OUT / "execution_clock_audit.csv", index=False)
    assert (
        len(audit) == 120
        and audit.days.sum() == 96030
        and audit.share_error.eq(0).all()
    )
    assert len(
        pd.read_csv(OUT / "annual.csv").drop_duplicates(
            ["capital", "spec", "clock", "phase", "segment", "variant"]
        )
    ) == len(tasks)
    assert len(pd.read_parquet(OUT / "P2/static_band_daily.parquet")) == 1391
    links = re.findall(r"\]\(([^)]+)\)", (OUT.parent / "REPORT.md").read_text())
    assert all(
        (OUT.parent / link).exists()
        for link in links
        if link not in ("delivery.sha256", "results/verification.json")
    )
    results = dict(
        registered_entries=verify.verify(ROOT / "registration.sha256"),
        parent_delivery_entries=dependencies,
        baseline_books=len(summaries),
        small_capital_books=len(tasks),
        account_days=int(audit.days.sum()),
        max_share_error=int(audit.share_error.max()),
        max_cash_error_cny=float(audit.cash_error.max()),
        clock_audits=len(clocks),
        historical_shadow_days=1391,
        preflight_coverage_rows=len(
            pd.read_parquet(OUT / "F0_daily_scenario_coverage.parquet")
        ),
        unique_scenario_security_days=len(
            pd.read_parquet(OUT / "F0_daily_scenario_keys.parquet")
        ),
        primary=json.loads((OUT / "verdicts.json").read_text()),
        prospective=json.loads((OUT / "P2/prospective_status.json").read_text())[
            "status"
        ],
    )
    (OUT / "verification.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    run()

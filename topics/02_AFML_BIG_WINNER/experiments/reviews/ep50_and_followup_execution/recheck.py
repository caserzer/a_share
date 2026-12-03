"""Verify EP50 seals and reproduce paired historical account comparisons."""

from hashlib import sha256
from pathlib import Path
import json
import subprocess
import sys
import numpy as np
import pandas as pd

REVIEW_DIR = Path(__file__).resolve().parent
EP50_ROOT = REVIEW_DIR.parents[1] / "pending/50_two_step_execution_and_shadow_book"
EP46_ROOT = REVIEW_DIR.parents[1] / "pending/46_forward_ridge_alpha101_h10"

sys.path[:0] = [
    str(EP50_ROOT / "followup_r1/code"),
    str(EP50_ROOT / "execution_r1/code"),
    str(EP50_ROOT / "code"),
    str(EP46_ROOT / "followup_v2/code"),
]

from verify_followup import sha256_or_lfs_oid, verify_manifest  # noqa: E402
from runtime50f import CAP, cents, holdings, prices, load_market, parent, fc  # noqa: E402
from accounts50f import ContinuousBook  # noqa: E402
from statistics50f import MONTHS, bootstrap_weights  # noqa: E402
from books50 import evaluate_corridor_close  # noqa: E402
from paths47 import PRIVATE  # noqa: E402
from base import contrasts, full_index  # noqa: E402


def verify_all_manifests() -> dict[str, object]:
    v1_count = verify_manifest(EP50_ROOT / "registration.sha256", EP50_ROOT)
    r1_count = verify_manifest(
        EP50_ROOT / "execution_r1/delivery.sha256", EP50_ROOT / "execution_r1"
    )
    fu_reg_count = verify_manifest(
        EP50_ROOT / "revisions/followup/1/registration.sha256", EP50_ROOT
    )
    fu_del_count = verify_manifest(
        EP50_ROOT / "followup_r1/delivery.sha256", EP50_ROOT / "followup_r1"
    )
    acc = json.loads(
        (EP50_ROOT / "execution_r1/results/P2/acceptance.json").read_text()
    )
    reg_sha = sha256((EP50_ROOT / "registration.sha256").read_bytes()).hexdigest()
    assert acc["registration_sha256"] == reg_sha
    inputs = pd.read_csv(EP50_ROOT / "followup_r1/results/F0/input_hashes.csv")
    repository = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], cwd=EP50_ROOT, text=True
        ).strip()
    )
    bases = {"repo": repository, "home": Path.home()}
    for item in inputs.itertuples():
        path = bases[item.base] / item.path
        if sha256_or_lfs_oid(path) != item.sha256:
            raise ValueError(f"Input checksum mismatch: {path}")
    return {
        "ep50_v1_manifest": v1_count,
        "ep50_r1_delivery": r1_count,
        "ep50_followup_v1_manifest": fu_reg_count,
        "ep50_followup_r1_delivery": fu_del_count,
        "followup_input_hashes": len(inputs),
        "p2_acceptance_sha256_match": True,
        "p2_accepted_at": acc["accepted_at"],
    }


def run_open5_reuse_control(m, groups, mode: str, phase: int, bmk: pd.Series):
    """Settle simulated sales at the final close before sizing the buy orders.

    Cash and holdings reflect those fills. Holdings and buy quantities are
    valued at the open, with a 5% premium cap. Buys settle at the final close.
    """
    book = ContinuousBook(m, groups, ("C_2step_strict", mode, phase, "base"))
    v1 = fc._v1()
    rejected_above_limit = 0
    rejected_limit_up = 0
    rejected_untradable = 0
    submitted_buys = 0
    unsubmitted_buys = 0
    total_buy_demands = 0

    for i in range(book.a, book.b + 1):
        book.i = i
        book.date = str(parent.DAYS[i].date())
        before = (book.cash + book.idle()).sum()
        book.plan = book.matched = book.fees = book.trades = book.min_count = (
            book.cash_flow
        ) = 0
        book.mark = m.op[i] if i == book.b else m.cl[i]
        prev = m.cl[i - 1]
        act = book.rotations(i)
        choices = book.choose(
            act,
            book.groups.get(i),
            prev,
            book.cash + book.claims + (book.pos + book.pending) @ np.nan_to_num(prev),
        )
        selected = {(p, j) for p, (_, _, names) in choices.items() for j, _ in names}
        obligations = {
            (p, j): int(book.pos[p, j])
            for p, j in zip(*np.where((book.pos > 0) & (book.due <= i)))
            if (p, j) not in selected
        }
        book.overnight()
        book.transfers(act, np.zeros(len(book.cash), dtype=int))

        if i < book.b:
            held = holdings(book.pos)
            pend = holdings(book.pending)
            ids = (
                {j for _, j in held}
                | {j for _, j in pend}
                | {j for _, j in obligations}
                | {j for _, _, names in choices.values() for j, _ in names}
            )
            opening = cents(book.cash)
            prev_px = prices(m.cl[i - 1], ids)
            open_px = prices(m.op[i], ids)
            close_px = prices(m.cl[i], ids)
            up_px = prices(m.up[i], ids)
            down_px = prices(m.down[i], ids)
            tradable = {j: bool(m.active_close[i, j]) for j in ids}
            rot_list = [
                fc.SleeveRotationChoice(p, h, k, tuple(j for j, _ in names))
                for p, (h, k, names) in choices.items()
            ]
            sel_due = {
                (r.sleeve, j): i + r.hold_sessions
                for r in rot_list
                for j in r.selected_securities
            }
            relevant = {j for _, j in obligations} | {j for _, j in sel_due}
            perms = {
                j: fc.can_trade_daily_close(
                    session_tradable=tradable.get(j, False),
                    close_cents=close_px.get(j),
                    up_limit_cents=up_px.get(j),
                    down_limit_cents=down_px.get(j),
                )
                for j in relevant
            }
            offers = {
                k: min(q, held.get(k, 0))
                for k, q in obligations.items()
                if held.get(k, 0) > 0 and down_px.get(k[1], 0) > 0
            }
            sold = v1.settle_step1_expiring_sells(
                opening_cash_cents=opening,
                opening_holdings=held,
                sell_obligations=offers,
                sell_limit_cents=down_px,
                exec_price_cents=close_px,
                can_sell={j: ok[1] for j, ok in perms.items()},
                star_mask=m.stars,
                trade_date=book.date,
                commission_rate=book.rate,
            )
            planned_s = dict(sold.planned_sell_shares)
            unsold_s = dict(sold.unsold_obligations)
            for (p, j), q in obligations.items():
                unavail = q - offers.get((p, j), 0)
                if unavail:
                    planned_s[j] = planned_s.get(j, 0) + unavail
                    unsold_s[p, j] = unsold_s.get((p, j), 0) + unavail
            sold = sold.__class__(
                **(
                    sold.__dict__
                    | {"planned_sell_shares": planned_s, "unsold_obligations": unsold_s}
                )
            )
            # The buy reference is known at the open. Cash and inventory depend on the simulated closing sale.
            frozen = fc._freeze_close_buys(
                "C_2step_strict",
                sold.confirmed_cash_cents,
                cents(book.claims),
                sold.post_sell_holdings,
                pend,
                rot_list,
                open_px,
                {},
                up_px,
                m.stars,
                m.symbol_map,
                book.date,
                book.rate,
                2.0,
            )
            bought = v1.settle_step2_buys(
                frozen,
                confirmed_cash_cents=sold.confirmed_cash_cents,
                post_sell_holdings=sold.post_sell_holdings,
                exec_price_cents=close_px,
                can_buy={j: ok[0] for j, ok in perms.items()},
                star_mask=m.stars,
            )
            sub_map = {
                o.security: (sum(o.external_by_sleeve), o.buy_limit_cents)
                for o in frozen.orders
            }
            for j in frozen.planned_buy_shares:
                total_buy_demands += 1
                sub_q, lim_c = sub_map.get(j, (0, None))
                if sub_q <= 0:
                    unsubmitted_buys += 1
                else:
                    submitted_buys += 1
                    if bought.external_bought_shares.get(j, 0) == 0:
                        if not tradable.get(j, False):
                            rejected_untradable += 1
                        elif close_px[j] >= up_px[j]:
                            rejected_limit_up += 1
                        elif close_px[j] > lim_c:
                            rejected_above_limit += 1

            rows = v1.two_step_fill_rows(
                i, sold, frozen, bought, signal_close_cents=prev_px
            )
            for row in rows:
                j = row.security
                isbuy = row.clock == "buy"
                q = int(row.filled_shares) * (1 if isbuy else -1)
                price = m.cl[i, j] if q else 0.0
                fee = (bought if isbuy else sold).fees_cents.get(j, 0)
                book.order(
                    j,
                    "buy_close" if isbuy else "sell_close",
                    row.reference_cents / 100,
                    float(row.planned_shares),
                    abs(q),
                    q,
                    price,
                    fee / 100,
                )
            book.cash += (np.array(bought.ending_cash_cents) - opening) / 100
            due_old = {key: int(book.due[key]) for key in held}
            book.pos.fill(0)
            for key, q in bought.ending_holdings.items():
                book.pos[key] = q
                book.due[key] = sel_due.get(key, due_old.get(key))

            paid = 0.0
            for j, v in book.pay.pop(i, []):
                book.cash += v
                book.claims -= v
                paid += v.sum()
            for j in m.records[i]:
                book.records[i, j] = book.pos[:, j].copy()
        else:
            paid = 0.0

        ph, js = np.nonzero(book.pos + book.pending)
        val = np.bincount(
            ph,
            weights=(book.pos[ph, js] + book.pending[ph, js]) * book.mark[js],
            minlength=len(book.cash),
        )
        idle = book.idle()
        wealth = book.cash + book.claims + val + idle
        if book.band and i < book.b:
            book.corridor = evaluate_corridor_close(
                book.corridor,
                round(wealth[: book.rs].sum() * 100),
                round(wealth[book.rs :].sum() * 100),
            )
        err = (book.cash + idle).sum() - before - paid - book.cash_flow
        assert abs(err) < 0.005 and book.cash.min() >= -1e-7
        book.log["daily"].append(
            (
                i,
                book.date,
                wealth.sum(),
                (book.cash + idle).sum(),
                book.claims.sum(),
                val.sum(),
                book.fees,
                book.plan,
                book.matched,
                book.trades,
                book.min_count,
                err,
            )
        )

    d = pd.DataFrame(
        book.log["daily"],
        columns="i date nav cash receivable stock_value fee plan matched trades min_triggers err".split(),
    )
    d = d.set_index(pd.to_datetime(d.date)).sort_index()
    z = d.iloc[:-1]
    bb = bmk.reindex(z.index)
    rr = z.nav.pct_change().iloc[1:]
    br = bb.pct_change().iloc[1:]
    act = rr - br
    markers = z.groupby(z.index.to_period("M")).apply(lambda a: a.index[-1])
    m_ret = pd.Series(
        {
            mo: d.loc[markers.loc[mo], "nav"] / d.loc[markers.loc[mo - 1], "nav"] - 1
            for mo in MONTHS
        }
    )
    u = pd.concat(
        [
            pd.DataFrame([{"nav": CAP}], index=[parent.DAYS[int(d.i.iloc[0]) - 1]]),
            z[["nav"]],
        ]
    )
    v_arr = u.nav.to_numpy()
    mdd = float((1 - v_arr / np.maximum.accumulate(v_arr)).max())
    return {
        "mode": mode,
        "phase": phase,
        "end_nav": float(d.nav.iloc[-1]),
        "net": float(d.nav.iloc[-1] / CAP - 1),
        "fill": float(d.matched.sum() / d.plan.sum()),
        "mean_cash": float((d.cash / d.nav).mean()),
        "min_rate": float(d.min_triggers.sum() / d.trades.sum()),
        "IR": float(np.sqrt(252) * act.mean() / act.std()),
        "beta": float(rr.cov(br) / br.var()),
        "mdd": mdd,
        "total_buy_demands": total_buy_demands,
        "unsubmitted_buys": unsubmitted_buys,
        "submitted_buys": submitted_buys,
        "rejected_untradable": rejected_untradable,
        "rejected_limit_up": rejected_limit_up,
        "rejected_above_limit": rejected_above_limit,
        "monthly_net": m_ret,
    }


def summarize_series_bp(s: pd.Series, w_full: np.ndarray) -> dict[str, float]:
    if not s.index.equals(MONTHS) or not np.isfinite(s).all():
        raise ValueError(
            "Expected a finite return difference for each of the 68 complete months"
        )
    v = s.to_numpy(float) * 10000
    draws = w_full @ v
    lo, hi = np.quantile(draws, [0.025, 0.975])
    ranked = pd.Series(v, index=MONTHS)
    drop3 = float(ranked.drop(ranked.nlargest(3).index).mean())
    drop6 = float(ranked.drop(ranked.nlargest(6).index).mean())
    return {
        "bp": float(v.mean()),
        "lo": float(lo),
        "hi": float(hi),
        "drop3": drop3,
        "drop6": drop6,
    }


def paired_ir_intervals(bmk: pd.Series) -> pd.DataFrame:
    pairs = [
        ("C_2step_proxy_drift_0_base", "M2_liq_5000000_drift"),
        ("C_2step_proxy_drift_0_base", "S20_knn_drift"),
        ("C_2step_proxy_drift_1_base", "M2_liq_5000000_drift"),
        ("C_2step_proxy_drift_1_base", "S20_knn_drift"),
        ("C_2step_proxy_band_0_base", "M2_liq_5000000_band"),
        ("C_2step_proxy_band_0_base", "S20_knn_band"),
        ("C_2step_proxy_band_1_base", "M2_liq_5000000_band"),
        ("C_2step_proxy_band_1_base", "S20_knn_band"),
        ("C_2step_proxy_band_0_base", "C_2step_proxy_drift_0_base"),
        ("C_2step_proxy_band_1_base", "C_2step_proxy_drift_1_base"),
        ("S20_knn_band", "S20_staticQ_band"),
        ("S20_knn_band", "S20_knn_drift"),
    ]

    fields = ["date", "i", "nav"]
    daily = pd.read_parquet(
        EP50_ROOT / "followup_r1/results/daily_accounts.parquet",
        columns=["book", *fields],
    )
    static = pd.read_parquet(
        EP50_ROOT / "execution_r1/results/P2/static_band_daily.parquet", columns=fields
    ).assign(book="S20_staticQ_band")
    daily = pd.concat([daily, static], ignore_index=True)
    daily["date"] = pd.to_datetime(daily["date"])
    close_rows = daily.loc[daily.i < daily.groupby("book").i.transform("max")]
    nav = close_rows.pivot(index="date", columns="book", values="nav").sort_index()
    nav = nav[sorted({book for pair in pairs for book in pair})]
    benchmark = bmk.reindex(nav.index)
    if nav.isna().any().any() or benchmark.isna().any():
        raise ValueError("Missing ordinary close for an account or the benchmark")

    active = (
        nav.pct_change(fill_method=None)
        .sub(benchmark.pct_change(fill_method=None), axis=0)
        .iloc[1:]
    )
    complete = active.loc[active.index.to_period("M").isin(MONTHS)]
    months = complete.index.to_period("M")
    groups = complete.groupby(months)
    counts = groups.size()
    if not counts.index.equals(MONTHS) or not np.isfinite(active.to_numpy()).all():
        raise ValueError("Incomplete paired active-return history")
    full_ir = np.sqrt(252) * active.mean() / active.std()
    complete_ir = np.sqrt(252) * complete.mean() / complete.std()

    # Every account in a draw uses the same three-month blocks of daily returns.
    weights = bootstrap_weights([len(MONTHS)]) * len(MONTHS)
    n = (weights @ counts.to_numpy())[:, None]
    sums = weights @ groups.sum().to_numpy()
    squares = weights @ complete.pow(2).groupby(months).sum().to_numpy()
    std = np.sqrt((squares - sums**2 / n) / (n - 1))
    draws = pd.DataFrame(np.sqrt(252) * (sums / n) / std, columns=complete.columns)

    rows = []
    for left, right in pairs:
        lo, hi = np.quantile(draws[left] - draws[right], [0.025, 0.975])
        rows.append(
            {
                "left": left,
                "right": right,
                "ir_left": full_ir[left],
                "ir_right": full_ir[right],
                "delta_ir_1389d": full_ir[left] - full_ir[right],
                "full_return_days": len(active),
                "paired_return_days_68m": len(complete),
                "delta_ir_68m": complete_ir[left] - complete_ir[right],
                "ci95_lo_68m": float(lo),
                "ci95_hi_68m": float(hi),
            }
        )
    return pd.DataFrame(rows)


def main():
    manifests = verify_all_manifests()
    print("=== 1. Manifest & Receipt Verification ===")
    print(json.dumps(manifests, indent=2))

    # Both sealed monthly contrasts use the same 2m candidate. Subtract it out.
    sealed_pairs = pd.read_csv(EP50_ROOT / "execution_r1/results/paired_months.csv")
    against_2m, against_20m = "raw_open - M2_2000000", "raw_open - M2_20000000"
    parent_pairs = sealed_pairs.loc[
        sealed_pairs.capital.eq(2_000_000)
        & sealed_pairs.phase.eq(0)
        & sealed_pairs.comparison.isin([against_2m, against_20m])
    ].pivot(index=["stage", "month"], columns="comparison", values="delta")
    parent_gap = (parent_pairs[against_20m] - parent_pairs[against_2m]).rename("delta")
    if parent_gap.isna().any() or parent_gap.groupby(
        level="stage"
    ).size().to_dict() != {1: 49, 2: 18}:
        raise ValueError(
            "Expected 49 and 18 paired months in the first-round parent comparison"
        )
    parent_stats = contrasts("2m - 20m parent", parent_gap.reset_index())[-1]
    print("First-round parent monthly gap in bp, with stage-specific bootstrap:")
    print(pd.Series(parent_stats)[["n", "bp", "lower", "upper"]].to_string())

    bmk = full_index()
    print("\n=== 2. Paired Active IR Bootstrap Intervals ===")
    ir_df = paired_ir_intervals(bmk)
    print(ir_df.to_string(index=False))

    accounts = pd.read_csv(EP50_ROOT / "followup_r1/results/accounts.csv").set_index(
        "book"
    )
    print(
        "\nIllustrative constant portfolio drag of 10 bp/month, spread over 252 trading days per year"
    )
    annual_drag = 12 * 10 / 10_000
    for mode in ("drift", "band"):
        proxy = accounts.loc[f"C_2step_proxy_{mode}_0_base"]
        parent_ir = accounts.at[f"M2_liq_5000000_{mode}", "IR"]
        stressed_ir = proxy.IR - annual_drag / proxy.TE
        print(
            f"{mode}: full-period IR {proxy.IR:.6f}, after drag {stressed_ir:.6f}, parent {parent_ir:.6f}"
        )

    print("\n=== 3. Counterfactual Intermediate Arm: C_2step_open5_reuse ===")
    m = load_market()
    raw_cl = (
        pd.read_parquet(PRIVATE / "close.parquet")
        .reindex(index=parent.DAYS, columns=m.symbols)
        .to_numpy()
    )
    m.active_close = (m.buy | m.sell) & np.isfinite(raw_cl) & (raw_cl > 0)
    groups = parent.frames(m)
    mo_sealed = pd.read_csv(EP50_ROOT / "followup_r1/results/monthly.csv")
    by_book = {
        k: g.set_index(pd.PeriodIndex(g.month, freq="M"))["net"].reindex(MONTHS)
        for k, g in mo_sealed.groupby("book")
    }
    w_full = bootstrap_weights([68])

    cf_rows = []
    split_rows = []
    for mode in ("drift", "band"):
        for phase in (0, 1):
            res = run_open5_reuse_control(m, groups, mode, phase, bmk)
            cf_rows.append({k: v for k, v in res.items() if k != "monthly_net"})
            s_open5 = res["monthly_net"]
            s_strict = by_book[f"C_2step_strict_{mode}_{phase}_base"]
            s_proxy = by_book[f"C_2step_proxy_{mode}_{phase}_base"]
            s_dclose = by_book[f"D_close_{mode}_{phase}_base"]
            s_m2_5m = by_book[f"M2_liq_5000000_{mode}"]
            s_m2_20m = by_book[f"S20_knn_{mode}"]

            # These account differences telescope month by month along the chosen sequence.
            after_sale = s_open5 - s_strict
            close_reference = s_proxy - s_open5
            total = s_proxy - s_strict
            np.testing.assert_allclose(
                after_sale + close_reference, total, rtol=0, atol=1e-14
            )
            for label, diff_s in [
                (
                    "open5_reuse - strict (post-sale freeze at open reference)",
                    after_sale,
                ),
                (
                    "proxy - open5_reuse (final close reference and 1% cap)",
                    close_reference,
                ),
                ("proxy - strict (registered accounts)", total),
                (
                    "open5_reuse - D_close (close-sale vs open-sale accounts)",
                    s_open5 - s_dclose,
                ),
                (
                    "open5_reuse - M2_liq_5000000 (vs same-cap parent)",
                    s_open5 - s_m2_5m,
                ),
                ("open5_reuse - S20_knn_20000000 (vs 20m parent)", s_open5 - s_m2_20m),
            ]:
                st = summarize_series_bp(diff_s, w_full)
                split_rows.append(
                    {"mode": mode, "phase": phase, "contrast": label, **st}
                )

    print(pd.DataFrame(cf_rows).to_string(index=False))
    print(
        "\n=== 4. Monthly differences along the strict, open5_reuse, proxy sequence ==="
    )
    print(pd.DataFrame(split_rows).to_string(index=False))

    print("\n=== 5. Simulated post-open and closing stock weights ===")
    exp = pd.read_parquet(
        EP50_ROOT / "followup_r1/results/M1/open_close_exposures.parquet"
    )
    whole = exp.groupby(["clock", "mode", "phase", "i"], as_index=False)[
        ["open_exposure_CNY", "post_open_nav", "stock_value", "close_nav"]
    ].sum()
    whole["daytime_stock_wt"] = whole["open_exposure_CNY"] / whole["post_open_nav"]
    whole["overnight_stock_wt"] = whole["stock_value"] / whole["close_nav"]
    leg_wt = exp.pivot_table(
        index=["clock", "mode", "phase", "i"],
        columns="leg",
        values="leg_open_stock_weight",
    ).reset_index()
    merged = whole.merge(leg_wt, on=["clock", "mode", "phase", "i"], validate="1:1")
    exp_summary = (
        merged.groupby(["clock", "mode", "phase"], as_index=False)[
            ["daytime_stock_wt", "overnight_stock_wt", "ridge", "h5"]
        ]
        .mean()
        .rename(columns={"ridge": "ridge_daytime_wt", "h5": "h5_daytime_wt"})
    )
    print(exp_summary.query("phase == 0").to_string(index=False))

    members = pd.read_parquet(
        EP50_ROOT / "followup_r1/results/M1/cohort_members.parquet",
        columns=["phase", "entry_i", "j"],
        filters=[("leg", "==", "ridge")],
    )
    names = members.groupby(["phase", "entry_i"]).j.agg(frozenset)
    phase0_day2 = names.loc[0].copy()
    phase0_day2.index = phase0_day2.index + 1
    phase1_day1 = names.loc[1]
    common = phase0_day2.index.intersection(phase1_day1.index)
    identical = phase0_day2.loc[common].eq(phase1_day1.loc[common]).sum()
    print(
        f"Ridge phase 0 day 2 vs phase 1 day 1: {len(common)} aligned dates, {identical} identical new-entry sets"
    )


if __name__ == "__main__":
    main()

from shared53 import CFG, OUT, benchmark, csv, folder, read, rt, stock_friction
import numpy as np
import pandas as pd
import yaml
import measure52 as measure
from statistics50f import bootstrap_weights


def main():
    new = [*CFG["static_arms"], *CFG["parking"]["arms"]]
    names = list(
        dict.fromkeys(
            new
            + [b for pairs in CFG["contrasts"].values() for _, b in pairs]
            + ["G01", "G02", "K088"]
        )
    )
    original = rt.folder
    rt.folder = lambda n, p: folder(n, p) if n in new else original(n, p)
    rt.CONFIG["arms"].update(
        yaml.safe_load((rt.ROOT / "parking.yaml").read_text())["arms"]
    )
    rt.CONFIG["arms"].update(
        {n: dict(label=n, stagger=n.startswith("R10_")) for n in new}
    )
    m = rt.engine.native.load_market()
    bench = benchmark()
    stats = []
    annual = []
    draws = []
    friction = []
    months = {}
    daily = {}
    segs = []
    episodes = []
    for p in (0, 1):
        for n in names:
            path = rt.folder(n, p)
            key = dict(phase=p, arm=n)
            stat, ds, es, ys, _, _, mo, d = measure.account(n, p, bench, m.star)
            stats.append(
                key
                | stat
                | dict(
                    planned=d.plan.sum(),
                    filled=d.matched.sum(),
                    terminal_nav=d.nav.iloc[-1],
                )
            )
            annual.extend(key | r for r in ys)
            draws.extend(key | r for r in ds)
            episodes.extend(key | r for r in es)
            months[p, n] = mo
            daily[p, n] = d
            for k, (a, b) in enumerate(CFG["statistics"]["ordinary_close_segments"], 1):
                block = d.loc[a:b]
                prior = d.loc[d.index < pd.Timestamp(a), "nav"]
                base = prior.iloc[-1] if len(prior) else rt.CAP
                segs.append(
                    key
                    | dict(
                        period=f"seg{k}",
                        net=block.nav.iloc[-1] / base - 1,
                        mdd=stat[f"seg{k}_mdd"],
                    )
                )
            segs.append(
                key | dict(period="full", net=stat["net"], mdd=stat["full_mdd"])
            )
            if n in CFG["static_arms"]:
                fr = stock_friction(
                    read(path, "sleeves"),
                    read(path, "stock_daily"),
                    read(path, "orders"),
                )
                friction.append(
                    key
                    | fr
                    | dict(
                        cash_pass=fr["stock_cash_rate"] <= 0.10,
                        fill_pass=fr["stock_all_plan_fill"] >= 0.90,
                        min_fee_pass=fr["stock_min_commission_rate"] < 0.25,
                    )
                )
    csv("account_metrics", stats)
    csv("annual", annual)
    csv("drawdowns", draws)
    csv("account_episodes", episodes)
    csv("stock_friction", friction)
    csv("segments", segs)
    metrics = pd.DataFrame(stats).set_index(["phase", "arm"])
    cols = [
        "net",
        "cagr",
        "calmar",
        "full_mdd",
        "seg1_mdd",
        "seg2_mdd",
        "fees",
        "mean_cash",
        "mean_etf",
        "full_mean_stock",
    ]
    gaps = []
    pairs = []
    monthly = []
    summary = []
    dailyrows = []
    seg = pd.DataFrame(segs).set_index(["phase", "arm", "period"])
    w = bootstrap_weights([68])
    for n in names:
        q = dict(arm=n)
        for k in cols:
            a, b = metrics.loc[(0, n), k], metrics.loc[(1, n), k]
            q[k + "_p0"] = a
            q[k + "_p1"] = b
            q[k + "_spread"] = a - b
            if k in cols[:6]:
                q[k + "_worse"] = max(a, b) if k.endswith("mdd") else min(a, b)
        summary.append(q)
    for group, contrasts in CFG["contrasts"].items():
        for n, b in contrasts:
            for p in (0, 1):
                key = dict(category=group, candidate=n, control=b, phase=p)
                d = daily[p, n]
                ref = daily[p, b]
                assert d.index.equals(ref.index)
                dailyrows.append(
                    pd.DataFrame(
                        {
                            "date": d.index,
                            "candidate_nav": d.nav,
                            "control_nav": ref.nav,
                            "nav_gap": d.nav - ref.nav,
                        }
                    )
                    .assign(**key)
                    .reset_index(drop=True)
                )
                g = (months[p, n] - months[p, b]) * 1e4
                assert len(g) == 68 and g.notna().all()
                lo, hi = np.quantile(w @ g, [0.025, 0.975])
                paired = key | dict(monthly_bp=g.mean(), low_bp=lo, high_bp=hi)
                pairs.append(paired)
                monthly.extend(key | dict(month=str(i), gap_bp=v) for i, v in g.items())
                for period in ("full", "seg1", "seg2"):
                    a1 = seg.loc[p, n, period]
                    a2 = seg.loc[p, b, period]
                    gaps.append(
                        key
                        | dict(
                            period=period,
                            net_gap_pp=100 * (a1.net - a2.net),
                            mdd_gap_pp=100 * (a1.mdd - a2.mdd),
                        )
                    )
    cmp = pd.DataFrame(gaps)
    for k in ["net_gap_pp", "mdd_gap_pp"]:
        ix = ["candidate", "control", "period"]
        z = cmp.pivot(index=ix, columns="phase", values=k)
        cmp = cmp.join((z[0] - z[1]).rename(k + "_phase_spread"), on=ix)
    paired = pd.DataFrame(pairs)
    for k in ["monthly_bp", "low_bp", "high_bp"]:
        z = paired.pivot(index=["candidate", "control"], columns="phase", values=k)
        paired = paired.join(
            (z[0] - z[1]).rename(k + "_p0_minus_p1"), on=["candidate", "control"]
        )
    csv("paired", paired)
    csv("contrast_periods", cmp)
    csv("phase_summary", summary)
    csv("monthly_paired", monthly)
    pd.concat(dailyrows, ignore_index=True).to_parquet(
        OUT / "daily_contrasts.parquet", index=False, compression="zstd"
    )


if __name__ == "__main__":
    main()

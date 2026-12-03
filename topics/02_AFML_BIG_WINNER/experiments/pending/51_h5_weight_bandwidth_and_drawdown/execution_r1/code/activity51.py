"""Audit D3 marked inventory and report frequency-control diagnostics and post-transfer returns."""

from statistics51 import *
from diagnostics51 import parent_daily, PEAK, TROUGH


def run():
    paired(True)
    yearly, post = [], []
    for ph in (0, 1):
        for policy in ("adaptive", "fixed", "drift", "frequency"):
            key = (
                f"frequency/p{ph}"
                if policy == "frequency"
                else gridkey(
                    band.GridArm(ph, 30, policy, None if policy == "drift" else 5)
                )
            )
            d = account(key).iloc[:-1].copy()
            previous = d.nav.shift(fill_value=CAP)
            d["turnover"] = d.withheld_cents / 100 / previous
            d["h5_ret"] = (d.h5_nav.diff() + d.net_to_ridge) / d.h5_nav.shift()
            d["ridge_ret"] = (d.ridge_nav.diff() - d.net_to_ridge) / d.ridge_nav.shift()
            for year, g in d.groupby(d.index.year):
                yearly.append(
                    dict(
                        phase=ph,
                        policy=policy,
                        year=year,
                        triggers=g.trigger.sum(),
                        outside=g.outside.sum(),
                        withheld_days=g.withheld_cents.gt(0).sum(),
                        withheld_turnover=g.turnover.sum(),
                        to_ridge_CNY=g.net_to_ridge.clip(lower=0).sum(),
                        to_h5_CNY=-g.net_to_ridge.clip(upper=0).sum(),
                        net=g.nav.iloc[-1] / previous.loc[g.index[0]] - 1,
                    )
                )
            for ix in np.flatnonzero(d.net_to_ridge != 0):
                side = "ridge" if d.net_to_ridge.iloc[ix] > 0 else "h5"
                donor = "h5" if side == "ridge" else "ridge"
                for horizon in (1, 5, 21):
                    sub = d.iloc[ix + 1 : ix + 1 + horizon]
                    full = len(sub) == horizon
                    recipient = (1 + sub[side + "_ret"]).prod() - 1 if full else np.nan
                    source = (1 + sub[donor + "_ret"]).prod() - 1 if full else np.nan
                    post.append(
                        dict(
                            phase=ph,
                            policy=policy,
                            transfer_date=d.index[ix],
                            receiving_leg=side,
                            amount=abs(d.net_to_ridge.iloc[ix]),
                            horizon=horizon,
                            complete=full,
                            recipient_return=recipient,
                            source_return=source,
                            recipient_minus_source=recipient - source,
                        )
                    )
    pd.DataFrame(yearly).to_csv(OUT / "frequency_actual_years.csv", index=False)
    pd.DataFrame(post).to_csv(OUT / "post_transfer_returns.csv", index=False)
    m = load_market()
    verification = []
    exposures = []
    for a in dict.fromkeys(a for _, a in band.diagnostic_arms()):
        key = diagkey(a, True)
        caps = ledger(key, "caps").set_index("i")
        dd = account(key)
        held = ledger(key, "custody")
        mark = (m.op if a.clock == "raw_open" else m.cl)[held.i, held.j]
        value = (
            held.assign(value=(held.shares + held.pending) * mark)
            .groupby("i")
            .value.sum()
        )
        actual = (value.reindex(caps.index, fill_value=0) * 100).round().astype("int64")
        err = actual - caps.selected_stock_cents
        if a.clock == "raw_open":
            assert err.abs().max() == 0
            orig = ledger(key, "raw_sold").set_index(["i", "j"]).final
            flows = ledger(key, "flows")
            neg = -flows[flows.shares < 0].groupby(["i", "j"]).shares.sum()
            assert orig.sub(neg, fill_value=0).abs().max() == 0
        else:
            assert err.max() <= 0
        breach = (actual - caps.limit_cents).clip(lower=0)
        assert (breach <= caps.passive_excess_cents).all()
        caps = caps.assign(
            actual_after_fills_cents=actual,
            actual_excess_cents=breach,
            actual_unused_cents=(caps.limit_cents - actual).clip(lower=0),
        )
        caps["key"] = key
        exposures.append(caps.reset_index())
        verification.append(
            dict(
                key=key,
                sessions=len(caps),
                scaled_days=(caps.scale_pct < 100).sum(),
                passive_days=(breach > 0).sum(),
                max_frozen_stock_overshoot_cents=max(0, err.max()),
                max_passive_excess_CNY=breach.max() / 100,
            )
        )
    pd.concat(exposures).to_parquet(OUT / "actual_frozen_exposure.parquet", index=False)
    pd.DataFrame(verification).to_csv(OUT / "cap_checks.csv", index=False)


if __name__ == "__main__":
    run()

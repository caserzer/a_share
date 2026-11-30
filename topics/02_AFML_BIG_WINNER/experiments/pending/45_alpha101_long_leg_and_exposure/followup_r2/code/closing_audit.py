from env45 import *
from followup_statistics import fit_bootstrap
import json


def main():
    st = pd.read_csv(RES / "periods.csv")
    future = pd.read_csv(RES / "hedge_accounts.csv")
    cols = []
    betas = []
    attributions = []
    months = pd.read_parquet(RES / "months.parquet")
    idx = full_index()
    spot = pd.read_parquet(next(BASE.parent.glob("36_*/private/market.parquet")))
    m = market(False)
    for fee in ["paper", "zero", "project"]:
        for scope, start, end in windows(m):
            for mode in ["dynamic", "isolated", "unhedged"]:
                a = pd.read_parquet(RES / "hedge" / fee / mode / f"{scope}.parquet")
                daily = a.nav.pct_change().iloc[1:-1]
                p = pd.concat(
                    [daily.rename("stock"), idx.pct_change().rename("market")],
                    axis=1,
                    join="inner",
                ).dropna()
                if scope.startswith("seg"):
                    mo = months[
                        (months.segment == scope)
                        & (months.fee == fee)
                        & (months.arm == "C1")
                    ].month
                    draws, point = fit_bootstrap(p, mo)
                    low, hi = np.percentile(draws[:, 1], [2.5, 97.5])
                    betas.append((fee, scope, mode, len(p), point[1], low, hi))
                prev = a.qty.shift(fill_value=0)
                prior_spot = spot.close.shift().reindex(a.index)
                spot_overnight = prev * 300 * (prior_spot - spot.open.reindex(a.index))
                intraday = (
                    a.qty
                    * 300
                    * (spot.open.reindex(a.index) - spot.close.reindex(a.index))
                )
                gross = a.overnight_pnl + a.intraday_pnl
                attributions.append(
                    (
                        fee,
                        scope,
                        mode,
                        gross.sum(),
                        (spot_overnight + intraday).sum(),
                        (gross - spot_overnight - intraday).sum(),
                        a.fees.sum(),
                        a.slip.sum(),
                        a.mirror_nav.iloc[-1] - 1,
                        a.nav.iloc[-1] - 1,
                    )
                )
            for arm in [
                "dynamic",
                "defense",
                "defense_strict",
                "fast",
                "slow",
                "defense_bridge",
                "unhedged",
            ]:
                if arm in ["dynamic", "unhedged"]:
                    r = future.query("scope==@scope and fee==@fee and mode==@arm").iloc[
                        0
                    ]
                    d = pd.read_parquet(RES / "hedge" / fee / arm / f"{scope}.parquet")
                    data = dict(
                        net=r.net,
                        max_drawdown=r.dd,
                        complete=pd.Timestamp(r.end) == pd.Timestamp(end)
                        and r.solvent
                        and r.ending_qty == 0,
                        fees=(r.fees + r.stock_fees) / 1e7,
                        average_equity=(d.invested / d.nav / 1e7).mean(),
                        weak_exposure=np.nan,
                    )
                else:
                    r = st.query("scope==@scope and fee==@fee and arm==@arm").iloc[0]
                    data = dict(
                        net=r.net,
                        max_drawdown=r.max_drawdown,
                        complete=pd.Timestamp(r.end) == pd.Timestamp(end),
                        fees=r.fees,
                        average_equity=1 - r.cash_fraction,
                        weak_exposure=r.weak_exposure,
                    )
                cols.append(dict(scope=scope, fee=fee, arm=arm, **data))
    df = pd.DataFrame(cols)
    rows = []
    for (fee, arm), g in df[df.scope.isin(["2022", "2023"])].groupby(["fee", "arm"]):
        valid = bool(
            g.complete.all()
            and (not arm.startswith("defense") or g.weak_exposure.ge(0.75).all())
        )
        rows.append(
            dict(
                fee=fee,
                arm=arm,
                eligible=valid,
                nonnegative_each=bool((g.net >= 0).all()) if valid else None,
                positive_each=bool((g.net > 0).all()) if valid else None,
                worst=g.net.min(),
            )
        )
    df.to_csv(RES / "absolute_accounts.csv", index=False)
    pd.DataFrame(rows).to_csv(RES / "weak_year_verdicts.csv", index=False)
    pd.DataFrame(
        betas, columns="fee scope mode daily_pairs beta lo95 hi95".split()
    ).to_csv(RES / "hedge_residual_beta.csv", index=False)
    pd.DataFrame(
        attributions,
        columns="fee scope mode gross_IF gross_equivalent_spot basis_effect future_fees slippage mirror_return net_return".split(),
    ).to_csv(RES / "hedge_attribution.csv", index=False)


if __name__ == "__main__":
    main()

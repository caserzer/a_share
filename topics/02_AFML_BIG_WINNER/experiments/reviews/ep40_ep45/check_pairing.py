"""Reproduce the frozen 70/30 diagnostics in REVIEW_ASSESSMENT.md. No new orders."""
import json
from pathlib import Path

import numpy as np
import pandas as pd


PENDING = Path(__file__).resolve().parents[2] / "pending"
RIDGE = next(PENDING.glob("43_*/outputs/accounts/300/W/buf"))
EP45 = next(PENDING.glob("45_*/followup_r2/results"))
B10 = EP45 / "books/B10/project"


def fees(flow):
    return 0.001 * flow.clip(lower=0).sum() - 0.002 * flow.clip(upper=0).sum()


def active_summary(returns):
    active = returns[["Ridge", "B10", "mix"]].sub(returns.market, axis=0)
    return pd.DataFrame({
        "daily_active_IR": np.sqrt(252) * active.mean() / active.std(),
        "annual_tracking_error": np.sqrt(252) * active.std(),
    })


def main():
    raw = json.loads(next(PENDING.glob("36_*/private/net_excess_20261116/H00300.CSI.json")).read_text())["data"]
    index = pd.DataFrame(raw["items"], columns=raw["fields"])
    index = index.set_index(pd.to_datetime(index.trade_date)).close.sort_index()
    ridge = pd.read_parquet(RIDGE / "daily.parquet").query("multiple == 1")
    r_month = pd.read_csv(RIDGE / "monthly.csv").query("multiple == 1")
    b_month = pd.read_parquet(EP45 / "months.parquet").query("fee == 'project' and arm == 'B10'")
    ridge_symbols = pd.read_csv(RIDGE.parents[3] / "symbols_300.csv")
    ep44_symbols = pd.read_csv(next(PENDING.glob("44_*/outputs/account_summary/symbols_300.csv")))
    np.testing.assert_array_equal(ridge_symbols.to_numpy(), ep44_symbols.to_numpy())
    daily, monthly = [], []
    for segment in (1, 2):
        seg = f"seg{segment}"
        r = ridge.loc[ridge.segment == segment].set_index("date").nav.sort_index()
        b = pd.read_parquet(B10 / f"{seg}.parquet").nav
        assert r.index.equals(b.index)
        # The terminal mark is at the open. All market comparisons use common closes.
        nav = pd.DataFrame({"Ridge": r, "B10": b, "market": index.reindex(r.index)}).iloc[:-1]
        assert not nav.isna().any().any()
        nav["mix"] = 0.7 * nav.Ridge + 0.3 * nav.B10
        returns = nav.pct_change().dropna()
        daily.append(returns)
        frozen = r_month.loc[r_month.segment == segment].merge(
            b_month.loc[b_month.segment == seg], on="month", validate="one_to_one")
        months = nav.groupby(nav.index.to_period("M")).last().pct_change().loc[pd.PeriodIndex(frozen.month, freq="M")]
        np.testing.assert_allclose(months[["Ridge", "B10", "market"]], frozen[["net_x", "net_y", "index_net"]], atol=1e-9)
        monthly.append(months)
        relative = nav[["Ridge", "B10", "mix"]].div(nav.market, axis=0)
        print(seg, len(returns), len(months), active_summary(returns), "relative MDD", (relative / relative.cummax() - 1).min())
        orders = [pd.read_parquet(RIDGE / str(segment) / "transactions.parquet"),
                  pd.read_parquet(B10 / f"{seg}_orders.parquet")]
        flows = [orders_leg.groupby(["day", "stock"]).flow.sum() for orders_leg in orders]
        np.testing.assert_allclose([fees(v) for v in flows], [o.fee.sum() for o in orders], atol=1e-10)
        first, second = (0.7 * flows[0]).align(0.3 * flows[1], fill_value=0)
        separate = fees(first) + fees(second)
        saving = separate - fees(first + second)
        print("fee saving / initial capital", saving, "saving / separate fees", saving / separate)
    print("pooled", active_summary(pd.concat(daily)))
    for label, sample in [("daily", pd.concat(daily)), ("monthly", pd.concat(monthly))]:
        print(label, len(sample), "raw correlation", sample.Ridge.corr(sample.B10),
              "active correlation", (sample.Ridge - sample.market).corr(sample.B10 - sample.market))


if __name__ == "__main__":
    main()

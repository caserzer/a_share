"""Show the first old/native divergence and annual 30/5 benchmark comparisons."""

from diagnostics51 import *


def run():
    native_dir = OUT / "F0/ep48_native/books/A/5000000/1"
    key = diagkey(band.DiagnosticArm("raw_open", 10, "pool_div_10", 0, "R500"), False)
    buy = pd.read_parquet(native_dir / "allocations.parquet")
    new = ledger(key, "flows")
    listed = ledger(key, "custody")
    keys = ["i", "p", "j"]
    flow = (
        buy.rename(columns={"phase": "p"})
        .groupby(keys)
        .flow.sum()
        .rename("native_flow")
        .to_frame()
        .join(new.groupby(keys).shares.sum().rename("standard_flow"), how="outer")
        .fillna(0)
    )
    old = pd.read_parquet(native_dir / "daily.parquet")
    first = flow[
        (flow.native_flow != flow.standard_flow)
        & (flow.index.get_level_values("i") <= old.i.max())
    ].index[0][0]
    m = load_market()
    x = flow.loc[first].copy()
    diff = x[x.native_flow != x.standard_flow].reset_index()
    j = int(diff.iloc[0].j)
    x = flow.reset_index().query("j==@j and i>=@first-1 and i<=@first+1").copy()
    x = x.merge(listed[keys + ["shares", "due"]], how="left", on=keys, validate="1:1")
    x["date"] = parent.DAYS[x.i]
    x["symbol"] = m.symbols[x.j]
    x["open_can_sell"] = m.sell[x.i, x.j]
    x["open_can_buy"] = m.buy[x.i, x.j]
    x.to_csv(OUT / "F0/native_first_flow_divergence.csv", index=False)
    table = pd.read_parquet(OUT / "grid_metrics.parquet")
    main = table[
        (table.target_pct == 30)
        & (table.base_width_pp.eq(5) | table.policy.eq("drift"))
    ]
    rows = []
    for v in main.to_dict("records"):
        for yr in range(2021, 2027):
            net = v[f"net_{yr}"]
            excess = v[f"excess_{yr}"]
            rows.append(
                dict(
                    phase=v["phase"],
                    policy=v["policy"],
                    year=yr,
                    net=net,
                    benchmark=net - excess,
                    excess=excess,
                )
            )
    pd.DataFrame(rows).to_csv(OUT / "primary_annual.csv", index=False)


if __name__ == "__main__":
    run()

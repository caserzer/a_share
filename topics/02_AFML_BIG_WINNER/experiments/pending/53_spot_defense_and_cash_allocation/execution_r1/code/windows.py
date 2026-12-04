from shared53 import CFG, benchmark, csv, old, quarter_windows, read, rt
import pandas as pd


def run():
    ix = benchmark()
    first, last = CFG["history"]["first_session"], CFG["history"]["last_close"]
    dates = ix.loc[first:last]
    prior = ix.loc[:first].index[-2]
    q, c = quarter_windows(ix, first, last, ["2021Q1", "2026Q4"])
    csv("benchmark_quarters", q)
    csv("cross_quarters", c)
    windows = []
    for period, g in dates.groupby(dates.index.to_period("Q")):
        windows.append(
            (str(period), ix.index[ix.index.get_loc(g.index[0]) - 1], g.index[-1])
        )
    for r in c.itertuples():
        windows.append((r.left + "/" + r.right, r.peak, r.trough))
    peak = dates.index[0]
    under = []
    for day, value in dates.iloc[1:].items():
        if value >= dates[peak]:
            if under:
                trough = dates.loc[under].idxmin()
                if len(under) >= 20 or dates[trough] <= 0.92 * dates[peak]:
                    windows.extend(
                        [
                            ("underwater", peak, day),
                            ("decline", peak, trough),
                            ("recovery", trough, day),
                        ]
                    )
            peak = day
            under = []
        else:
            under.append(day)
    if under:
        trough = dates.loc[under].idxmin()
        if len(under) >= 20 or dates[trough] <= 0.92 * dates[peak]:
            windows.extend(
                [
                    ("underwater_censored", peak, under[-1]),
                    ("decline", peak, trough),
                    ("partial_recovery", trough, under[-1]),
                ]
            )
    rows = []
    for ph in (0, 1):
        for name in CFG["sealed_diagnostics"]["common_windows"]["accounts"]:
            d = read(old(name, ph), "daily")
            d.index = pd.to_datetime(d.date)
            nav = pd.concat([pd.Series([5e6], index=[prior]), d.nav])
            for label, a, b in windows:
                v = nav.loc[a:b]
                net = v.iloc[-1] / v.iloc[0] - 1
                bench = ix[b] / ix[a] - 1
                g = d.loc[(d.index > a) & (d.index <= b)]
                rows.append(
                    dict(
                        window=label,
                        start=a,
                        end=b,
                        phase=ph,
                        arm=name,
                        net=net,
                        benchmark=bench,
                        excess=net - bench,
                        mdd=(1 - v / v.cummax()).max(),
                        exposure=(g.stock_value / g.nav).mean(),
                    )
                )
    csv("common_windows", rows)
    top = pd.read_csv(rt.OUT / "deepest_three.csv")
    csv(
        "control_episodes",
        top[top.arm.isin(CFG["sealed_diagnostics"]["common_windows"]["accounts"])],
    )


if __name__ == "__main__":
    run()

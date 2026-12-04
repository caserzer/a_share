"""Read audited journals and compare sealed historical windows at identical closing marks."""

from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

RUN = Path(__file__).resolve().parents[1]
OUT = RUN / "results"
EXT = RUN.parents[1] / "54_dynamic_reserve_and_h5_attribution/execution_r1/extension"
ARMS = ["R5_CASH", "R5_BOND", "R5_MIX", "R10_CASH", "R10_BOND", "R10_MIX", "R10_FULL"]
BASE, LAST = "2026-10-12", "2026-12-04"


def drawdown(nav):
    underwater = 1 - nav / nav.cummax()
    trough = underwater.idxmax()
    high = nav.loc[:trough].max()
    peak = nav.loc[:trough][nav.loc[:trough].eq(high)].index[-1]
    recovered = nav.loc[trough:][nav.loc[trough:] >= high]
    return dict(
        mdd=underwater.at[trough],
        peak=peak,
        trough=trough,
        recovery=recovered.index.min() if len(recovered) else None,
    )


def main():
    bench = (
        pd.read_csv(EXT / "official_benchmark_closes.csv", index_col=0)
        .iloc[:, 0]
        .loc[BASE:LAST]
    )
    index_net = bench.iloc[-1] / bench.iloc[0] - 1
    rows, paths = [], {}
    for phase in (0, 1):
        for name in ARMS:
            loc = OUT / "books" / f"p{phase}" / name
            daily = pd.read_parquet(loc / "daily.parquet").set_index(
                "date", verify_integrity=True
            )
            path = daily.nav.loc[BASE:LAST]
            assert len(path) == 40 and path.index.equals(bench.index)
            z = daily.loc[path.index[1:]]
            net = path.iloc[-1] / path.iloc[0] - 1
            transition = pd.read_csv(loc / "overlap.csv").iloc[-1]
            assert transition.date == BASE and transition.mark == "open"
            paths[name, phase] = path
            full = pd.concat(
                [pd.Series([5_000_000.0], index=["2021-01-11 opening"]), daily.nav]
            )
            whole = drawdown(full)
            rows.append(
                dict(
                    arm=name,
                    phase=phase,
                    ordinary_days=len(z),
                    base_close=BASE,
                    start=z.index[0],
                    end=z.index[-1],
                    finite_terminal_open=transition.finite_nav,
                    extended_transition_open=transition.extended_nav,
                    transition_close=path.iloc[0],
                    transition_net=path.iloc[0] / transition.extended_nav - 1,
                    ending_nav=path.iloc[-1],
                    extension_net=net,
                    index_net=index_net,
                    excess=net - index_net,
                    **drawdown(path),
                    fees=z.fee.sum(),
                    fill=z.matched.sum() / z.plan.sum(),
                    mean_stock=(z.stock_value / z.nav).mean(),
                    continuous_net=path.iloc[-1] / 5_000_000 - 1,
                    continuous_mdd=whole["mdd"],
                    continuous_peak=whole["peak"],
                    continuous_trough=whole["trough"],
                )
            )
    static = pd.DataFrame(rows).set_index(["arm", "phase"], verify_integrity=True)
    static.to_csv(OUT / "account_metrics.csv")
    dynamic = pd.read_csv(EXT / "account_metrics.csv")
    dynamic = dynamic[dynamic.arm.str.startswith("TEN_")].set_index(
        ["arm", "phase"], verify_integrity=True
    )
    assert len(dynamic) == 18 and dynamic.ordinary_days.eq(39).all()
    assert (
        pd.to_datetime(dynamic.base_close).eq(pd.Timestamp(BASE)).all()
        and pd.to_datetime(dynamic.end).eq(pd.Timestamp(LAST)).all()
    )
    np.testing.assert_allclose(dynamic.index_net, index_net, atol=1e-12, rtol=0)
    pairs = []

    def compare(arm, phase, data, ref):
        b = static.loc[ref, phase]
        pairs.append(
            dict(
                arm=arm,
                phase=phase,
                control=ref,
                net_gap_pp=100 * (data.extension_net - b.extension_net),
                mdd_gap_pp=100 * (data.mdd - b.mdd),
                fill_gap_pp=100 * (data.fill - b.fill),
            )
        )

    for (arm, phase), data in dynamic.iterrows():
        for ref in ARMS[3:]:
            compare(arm, phase, data, ref)
    for p in (0, 1):
        for asset in ("CASH", "BOND", "MIX"):
            name = "R10_" + asset
            compare(name, p, static.loc[name, p], "R5_" + asset)
    assert len(pairs) == 78
    pd.DataFrame(pairs).to_csv(OUT / "direct_pairs.csv", index=False)
    fig, axes = plt.subplots(
        2, 2, figsize=(13, 7.5), sharex=True, sharey="row", layout="constrained"
    )
    for p in (0, 1):
        series = {n: paths[n, p] for n in ARMS}
        for name in ["TEN_CORRIDOR", "TEN_INTRA"]:
            d = (
                pd.read_parquet(EXT / "books" / f"p{p}" / name / "daily.parquet")
                .set_index("date")
                .nav
            )
            series[name] = d.loc[BASE:LAST]
        series["CSI 300 TR"] = bench
        for k, (name, path) in enumerate(series.items()):
            assert path.index.equals(bench.index)
            date = pd.to_datetime(path.index)
            style = (
                "--" if name.startswith("TEN") else ":" if name == "CSI 300 TR" else "-"
            )
            color = "black" if name == "CSI 300 TR" else f"C{k}"
            axes[0, p].plot(
                date,
                100 * (path / path.iloc[0] - 1),
                linestyle=style,
                color=color,
                label=name,
            )
            axes[1, p].plot(
                date, 100 * (path / path.cummax() - 1), linestyle=style, color=color
            )
        axes[0, p].set_title(f"Phase {p}")
        for ax in axes[:, p]:
            ax.axhline(0, color="#777777", lw=0.6)
            ax.grid(alpha=0.2)
            ax.tick_params(axis="x", labelrotation=25)
    axes[0, 0].set_ylabel("Net return since Oct 12 close (%)")
    axes[1, 0].set_ylabel("Drawdown since Oct 12 close (%)")
    fig.legend(
        *axes[0, 0].get_legend_handles_labels(),
        loc="outside lower center",
        ncol=5,
        fontsize=9,
    )
    fig.savefig(OUT / "extension_paths.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main()

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from books50 import directory
from environment50 import OUT


def run():
    rows = []
    for phase in (0, 1):
        for seg in (1, 2):
            legs = {}
            for spec in [
                "C5_scaled_nosub",
                "C5_scaled_sub",
                "C5_legacy45_nosub",
                "C5_legacy45_sub",
            ]:
                path = directory((5000000, spec, "raw_open", phase, seg, "base"))
                d = pd.read_parquet(path / "daily.parquet").iloc[:-1]
                sleeve = pd.read_parquet(path / "sleeves.parquet")
                sleeve = sleeve.assign(
                    wealth=sleeve.cash
                    + sleeve.earmark
                    + sleeve.stock_value
                    + sleeve.receivable,
                    leg=np.where(sleeve.p < 5, "ridge", "H5"),
                )
                panel = sleeve.pivot_table(
                    index="i", columns="leg", values="wealth", aggfunc="sum"
                ).loc[d.i]
                np.testing.assert_allclose(panel.sum(axis=1), d.nav, rtol=0, atol=1e-7)
                ends = panel.groupby(
                    pd.to_datetime(d.date).dt.to_period("M").to_numpy()
                ).last()
                legs[spec] = ends.diff().div(ends.sum(axis=1).shift(), axis=0)
            mo = pd.read_csv(OUT / "months.csv")
            scope = mo.query(
                "capital==5000000 and clock=='raw_open' and phase==@phase and segment==@seg and variant=='base'"
            )
            for a, b in [
                ("C5_scaled_sub", "C5_scaled_nosub"),
                ("C5_legacy45_sub", "C5_legacy45_nosub"),
                ("C5_scaled_sub", "C5_legacy45_sub"),
                ("C5_scaled_nosub", "C5_legacy45_nosub"),
            ]:
                grid = scope.pivot(index="month", columns="spec", values="net")
                delta = legs[a] - legs[b]
                delta.index = delta.index.astype(str)
                delta = delta.loc[grid.index] * 10000
                np.testing.assert_allclose(
                    delta.sum(axis=1), (grid[a] - grid[b]) * 10000, atol=1e-8, rtol=0
                )
                rows.append(
                    delta.reset_index().assign(
                        comparison=a + " - " + b, phase=phase, segment=seg
                    )
                )
    frame = pd.concat(rows, ignore_index=True)
    frame.to_csv(OUT / "M1_2_monthly_leg_differences.csv", index=False)
    frame.groupby(["comparison", "phase"])[["H5", "ridge"]].mean().to_csv(
        OUT / "M1_2_leg_contributions_bp.csv"
    )
    fig, axs = plt.subplots(2, 1, figsize=(9, 6.5), sharex=True, layout="constrained")
    for ax, (cap, spec) in zip(
        axs, [(2000000, "C2_sub"), (5000000, "C5_scaled_nosub")]
    ):
        for clock, label, color in [
            ("raw_open", "Same open", "#305f89"),
            ("D_close", "Buy at close", "#bf643d"),
            ("D_nextopen", "Buy at next open", "#27806e"),
        ]:
            d = pd.read_parquet(
                directory((cap, spec, clock, 0, 0, "base")) / "daily.parquet"
            )
            ax.plot(
                pd.to_datetime(d.date),
                d.nav / 10000,
                label=label,
                color=color,
                linewidth=1.2,
            )
        ax.axvline(pd.Timestamp("2025-03-03"), ls=":", color=".45", lw=1)
        ax.set(
            title=f"CNY {cap / 1e6:.0f} million  |  {spec}", ylabel="NAV (CNY 10,000)"
        )
        ax.grid(axis="y", alpha=0.22)
    axs[0].legend(ncol=3, loc="upper left", frameon=False)
    fig.suptitle("EP50 continuous daily scenarios | phase 0, baseline fees")
    fig.savefig(OUT / "daily_scenarios.png", dpi=165)
    plt.close(fig)


if __name__ == "__main__":
    run()

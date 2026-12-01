from base import *
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter


def run():
    fig, axs = plt.subplots(2, 2, figsize=(11.2, 7.6), layout="constrained")
    c = ["#244a70", "#cc7342", "#158378", "#80679b"]
    ax = axs[0, 0]
    for col, (arm, name) in enumerate(
        [("drift", "Drift"), ("annual", "Annual"), ("band", "65 / 75 band")]
    ):
        d = pd.read_parquet(OUT / "M4/daily.parquet", filters=[("arm", "==", arm)])
        ax.plot(d.date, d.nav, color=c[col], label=name, lw=1.4)
    ax.axvline(pd.Timestamp("2025-03-03"), linestyle=":", color="#777777")
    ax.set(title="M4   |   Continuous net asset value", ylabel="Initial capital = 1")
    ax.legend(frameon=False, fontsize=8)
    ax = axs[0, 1]
    g = pd.read_csv(OUT / "I2/heldout_contrasts.csv").query(
        "comparison=='B_A' and not omit_transition"
    )
    labs = ["Stage 1", "Stage 2", "Stage 3", "Paired"]
    xs = np.arange(4)
    for j, r in enumerate(g.itertuples()):
        ax.errorbar(
            j,
            r.bp,
            [[r.bp - r.lower], [r.upper - r.bp]],
            color=c[j],
            fmt="o",
            capsize=4,
        )
    ax.axhline(0, color="#666666", lw=0.8)
    ax.set_xticks(xs, labs)
    ax.set(
        title="I2   |   Within-sector selection minus broad basket",
        ylabel="Net bp per month, 95% interval",
    )
    ax = axs[1, 0]
    g = pd.read_csv(OUT / "E2a/metrics.csv")
    for n, arm in enumerate(["Rbuf", "mix"]):
        for j, stage in enumerate(["seg1", "seg2"]):
            z = g.query("arm==@arm and scope==@stage and tariff=='full'").sort_values(
                "capital"
            )
            ax.plot(
                np.arange(3),
                z.fill_rate,
                marker=["o", "s"][j],
                ls=["-", "--"][j],
                color=c[n],
                label=arm + " / " + stage,
            )
    ax.axhline(0.90, linestyle=":", color="#777777")
    ax.set_xticks([0, 1, 2], ["2m", "5m", "20m"])
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.set(
        title="E2a   |   Filled share of planned external turnover",
        xlabel="Starting capital, CNY",
    )
    ax.legend(frameon=False, fontsize=8, ncol=2)
    ax = axs[1, 1]
    d = pd.read_parquet(OUT / "D4/accounts.parquet")
    for n, year in enumerate(["2022", "2023"]):
        for j, mode in enumerate(["dynamic", "unhedged"]):
            v = d[(d.scope == year) & (d["mode"] == mode)].sort_values("date")
            ax.plot(
                np.arange(len(v)),
                v.nav - 1,
                color=c[n],
                ls=["-", "--"][j],
                label=year + " / " + mode,
                lw=1.2,
            )
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.set(
        title="D4   |   Independently funded weak years",
        xlabel="Trading session",
        ylabel="Net return",
    )
    ax.legend(frameon=False, fontsize=8, ncol=2)
    for ax in axs.flat:
        ax.spines[["right", "top"]].set_visible(False)
        ax.grid(axis="y", alpha=0.15)
        ax.title.set_fontsize(11)
    fig.savefig(OUT / "comparison.png", dpi=165)
    plt.close(fig)


if __name__ == "__main__":
    run()

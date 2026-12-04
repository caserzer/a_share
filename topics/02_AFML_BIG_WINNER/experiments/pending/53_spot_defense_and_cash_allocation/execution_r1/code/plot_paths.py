import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from shared53 import OUT, folder, old, read
import pandas as pd


def run():
    fig, axes = plt.subplots(
        3, 1, figsize=(10, 8), sharex=True, constrained_layout=True
    )
    for ax, (title, names) in zip(
        axes,
        [
            ("Five Ridge sleeves", ["R5_CASH", "R5_BOND", "R5_MIX"]),
            ("Ten Ridge sleeves", ["R10_CASH", "R10_BOND", "R10_MIX", "R10_FULL"]),
            ("Return of reserve cash", ["P00", "P_LEG", "P_SLEEVE"]),
        ],
    ):
        for color, name in zip(["#506477", "#166f64", "#bb6b13", "#95445e"], names):
            for ph in (0, 1):
                path = old(name, ph) if name == "P00" else folder(name, ph)
                d = read(path, "daily")
                ax.plot(
                    pd.to_datetime(d.date),
                    d.nav / 1e6,
                    color=color,
                    ls="--" if ph else "-",
                    lw=1.05,
                    label=name if ph == 0 else None,
                )
        ax.set_title(title, loc="left", fontsize=11)
        ax.set_ylabel("CNY million")
        ax.grid(axis="y", alpha=0.22)
        ax.legend(loc="upper left", ncol=len(names), frameon=False, fontsize=8)
    fig.suptitle(
        "EP53 historical accounts   |   Phase 0  solid    Phase 1  dashed", fontsize=13
    )
    fig.savefig(OUT / "historical_nav.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    run()

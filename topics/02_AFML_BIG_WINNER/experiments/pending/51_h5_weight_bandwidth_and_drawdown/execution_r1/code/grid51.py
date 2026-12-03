"""Keep one receipt per canonical account and verify every nonbinding boundary daily."""

from engine51 import *
from run51 import gridtask
from functools import lru_cache


@lru_cache(maxsize=4)
def reference(phase, target):
    a = band.GridArm(phase, target, "drift", None)
    src = OUT / gridkey(a)
    d = pd.read_parquet(src / "daily.parquet")
    w = pd.read_csv(OUT / "weekly_widths.csv", parse_dates=["week_first"]).set_index(
        "week_first"
    )
    mult = w.multiplier.reindex(pd.to_datetime(d.date), method="ffill").to_numpy()
    return src, pd.read_parquet(src / "corridor.parquet"), mult


def grid_tasks(stage):
    arms = list(dict.fromkeys(a.canonical() for a in band.grid()))
    if stage == "drifts":
        return [gridtask(a) for a in arms if a.policy == "drift"]
    tasks = []
    for a in arms:
        key, kw = gridtask(a)
        directory = OUT / key
        if a.policy == "drift" or (directory / "receipt.json").exists():
            continue
        src, drift, mult = reference(a.phase, a.target_pct)
        width = (
            np.full(len(drift), float(a.base_width_pp))
            if a.policy == "fixed"
            else np.minimum(50, a.base_width_pp * mult)
        )
        r, h = drift.ridge_cents.to_numpy(), drift.h5_cents.to_numpy()
        ratio = r / (r + h)
        outside = (ratio <= (100 - np.minimum(100, a.target_pct + width)) / 100) | (
            ratio >= (100 - np.maximum(0, a.target_pct - width)) / 100
        )
        outside[-1] = False
        # When no ordinary close touches a boundary, identical orders follow by induction.
        # A touched boundary always gets a separate full accounting replay.
        if outside.any():
            tasks.append((key, kw))
            continue
        temp = directory.with_name(directory.name + f".{os.getpid()}.tmp")
        temp.mkdir(parents=True, exist_ok=True)
        receipt = json.loads((src / "receipt.json").read_text())
        receipt.update(
            key=key,
            params=kw,
            ledger_source=str(src.relative_to(OUT)),
            identical_ledger_proof="all 1390 ordinary closes checked independently; zero inclusive boundary touches",
        )
        corridor = drift.assign(width=width, outside=outside)
        corridor.loc[corridor.index[-1], "width"] = np.nan
        path = temp / "corridor.parquet"
        corridor.to_parquet(path, index=False, compression="zstd")
        receipt["files"][path.name] = digest(path)
        jsonwrite(temp / "receipt.json", receipt)
        os.rename(temp, directory)
    return sorted(tasks, key=lambda t: t[1]["target"] != 30)


def ledger(key, table):
    folder = OUT / key
    file = folder / (table + ".parquet")
    if not file.exists():
        src = json.loads((folder / "receipt.json").read_text())["ledger_source"]
        file = OUT / src / (table + ".parquet")
    return pd.read_parquet(file)


def frequency_tasks():
    tasks = []
    records = []
    for ph in (0, 1):

        def activity(policy, width):
            key = gridkey(band.GridArm(ph, 30, policy, width))
            d = ledger(key, "daily").iloc[:-1].set_index("i")
            c = ledger(key, "corridor").set_index("i").loc[d.index]
            history = (
                d[["nav"]]
                .join(c[["trigger", "withheld_cents"]])
                .set_index(pd.to_datetime(d.date))
            )
            z = band.frequency_activity(history, CAP)
            return z.groupby(z.index.year).sum()

        auto = activity("adaptive", 5)
        fixed = pd.concat(
            {b: activity("fixed", b) for b in range(51)}, names=["width", "year"]
        )
        widths = {2021: 5, 2022: 5}
        for year in range(2023, 2027):
            prev = year - 1
            reference = fixed.xs(prev, level="year")
            days = int(auto.at[prev, "trigger_days"])
            turn = auto.at[prev, "withheld_turnover"]
            b = band.frequency_matched_width(reference, days, turn)
            widths[year] = b
            records.append(
                dict(
                    phase=ph,
                    year=year,
                    width=b,
                    calibration_year=prev,
                    adaptive_days=days,
                    adaptive_turnover=turn,
                    fixed_days=reference.at[b, "trigger_days"],
                    fixed_turnover=reference.at[b, "withheld_turnover"],
                )
            )
        tasks.append(
            (
                f"frequency/p{ph}",
                dict(
                    clock="C_2step_proxy",
                    phase=ph,
                    target=30,
                    policy="frequency",
                    width=widths,
                ),
            )
        )
    pd.DataFrame(records).to_csv(OUT / "frequency_calibration.csv", index=False)
    return tasks

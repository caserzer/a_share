"""Check the newly generated daily/sleeve ledgers against all six EP50 controls."""

from engine51 import *
from run51 import controls
import runpy

check_corridor = runpy.run_path(str(ROOT / "code/verify_registration.py"))[
    "check_corridor"
]
import yaml


def main():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    rows = []
    for key, kw in controls():
        if kw["policy"] == "adaptive":
            continue
        mode = "band" if kw["policy"] == "fixed" else "drift"
        task = (kw["clock"], mode, kw["phase"], "base")
        path = OUT / key
        for name in [
            "daily",
            "sleeves",
            "orders",
            "custody",
            "flows",
            "actions",
            "transfers",
        ]:
            new = pd.read_parquet(path / (name + ".parquet"))
            old = read_book(task, name)
            pd.testing.assert_frame_equal(new, old, check_exact=True, check_dtype=False)
            rows.append(dict(key=key, table=name, rows=len(new), max_error=0))
        mon = pd.read_parquet(path / "corridor.parquet").merge(
            read_book(task, "corridor"),
            on="i",
            suffixes=("", "_old"),
            validate="one_to_one",
        )
        for c in ["trigger", "direction", "remaining_cents", "withheld_cents"]:
            pd.testing.assert_series_equal(mon[c], mon[c + "_old"], check_names=False)
        assert ((mon.net_to_ridge - mon.net_to_ridge_CNY).abs() < 0.005).all()
        if mode == "band":
            mon.date = pd.to_datetime(mon.date)
            d = (
                pd.read_parquet(path / "daily.parquet")
                .set_index(mon.date)
                .assign(capital=CAP)
            )
            check_corridor(
                path / "sleeves.parquet", mon, d, cfg["historical_anchors"], kw["phase"]
            )
        rows.append(dict(key=key, table="corridor", rows=len(mon), max_error=0))
    pd.DataFrame(rows).to_csv(OUT / "F0/parity.csv", index=False)


if __name__ == "__main__":
    main()

"""Decompose high-priced seats, minimum commissions, cross-break transfers, and verify inputs."""

import hashlib
import json
import platform
import numpy as np
import pandas as pd
import pyarrow
import yaml
from inputs49 import ROOT, OUT, parent, verify
from paths47 import PRIVATE, RUN as EP47_RUN, WIDE
from features47 import D2


def run():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    f0 = parent.F0 / "universe.parquet"
    u = pd.read_parquet(f0)
    exact = (
        (u.n_ami >= 30) & np.isfinite(u.amihud20_raw) & (3 * u.rank_ami <= 2 * u.n_ami)
    )
    assert np.array_equal(exact, u.ami_ok)
    assert pd.to_datetime(u.signal_date).eq(parent.DAYS[u.entry_idx - 1]).all()
    assert not u.duplicated(["entry_idx", "instrument"]).any()
    varying = (u.groupby("entry_idx").size() // 10 != 29).sum()
    assert varying == 163
    for rank in ["r", "q"]:
        ri = u.groupby("entry_idx")[rank].agg(["min", "max", "nunique", "size"])
        assert (
            (ri["min"] == 1).all()
            and (ri["max"] == ri["size"]).all()
            and (ri["nunique"] == ri["size"]).all()
        )
    paths = [
        (ROOT / v).resolve()
        for k, v in cfg["sources"].items()
        if v.endswith(".parquet")
    ]
    paths += [
        PRIVATE / (f + ".parquet")
        for f in [
            "open",
            "close",
            "qfq_open",
            "qfq_close",
            "market",
            "opening_trade_status_v2",
            "limits/daily",
            "suspensions/daily",
        ]
    ]
    paths += [
        D2 / "corporate_actions.parquet",
        D2 / "rights_issues.parquet",
        WIDE / "limits/daily.parquet",
        EP47_RUN / "sources/ep46_followup_v2/sources/daily.parquet",
        EP47_RUN / "sources/ep46_followup_v2/sources/stock_basic.parquet",
    ]
    paths.append(PRIVATE / "net_excess_20261116/H00300.CSI.json")
    paths.extend(ROOT.parent.glob("45_*/followup_r2/sources/raw/index_daily-*"))
    paths += list((EP47_RUN / "sources/dividend").glob("*.json.gz"))
    inputs = []
    for path in sorted(set(paths)):
        with path.open("rb") as src:
            if path.suffix == ".parquet":
                assert src.read(4) == b"PAR1"
            src.seek(0)
            sha = hashlib.file_digest(src, "sha256").hexdigest()
        inputs.append(dict(path=str(path), bytes=path.stat().st_size, sha256=sha))
    pd.DataFrame(inputs).to_csv(OUT / "execution_inputs.csv", index=False)
    (OUT / "preflight.json").write_text(
        json.dumps(
            dict(
                registration_entries=verify.verify(ROOT / "registration.sha256"),
                signal_days=u.entry_idx.nunique(),
                stock_days=len(u),
                variable_ridge_seat_days=int(varying),
                parent_parity_books=6,
                private_and_frozen_files=len(inputs),
                python=platform.python_version(),
                numpy=np.__version__,
                pandas=pd.__version__,
                pyarrow=pyarrow.__version__,
            ),
            indent=2,
        )
        + "\n"
    )
    rows = []
    transfer = []
    for cap, primary in [(2000000, "C2_full"), (5000000, "C5_full")]:
        for mode in ["drift", "band"]:
            cont = OUT / "arms" / primary / str(cap) / mode / "0/0"
            tx = pd.read_parquet(cont / "transfers.parquet")
            d = pd.read_parquet(cont / "daily.parquet")
            for date in ["2025-02-28", "2025-03-03", "2026-10-12"]:
                r = d[d.date == date].iloc[0]
                st = pd.read_parquet(cont / "sleeves.parquet").query("i==@r.i")
                held = pd.read_parquet(cont / "custody.parquet").query("i==@r.i")
                moved = tx[tx.i <= r.i]
                transfer.append(
                    dict(
                        capital=cap,
                        variant=mode,
                        date=date,
                        nav=r.nav,
                        cash=r.cash,
                        stock=r.stock_value,
                        receivable=r.receivable,
                        settled_shares=held.shares.sum(),
                        pending_shares=held.pending.sum(),
                        positions=r.positions,
                        cumulative_withheld=moved.loc[
                            moved.event == "withheld", "cents"
                        ].sum()
                        / 100,
                        cumulative_released=moved.loc[
                            moved.event == "released", "cents"
                        ].sum()
                        / 100,
                        earmarked=st.earmark.sum(),
                    )
                )
                assert (
                    abs(
                        transfer[-1]["cumulative_withheld"]
                        - transfer[-1]["cumulative_released"]
                        - st.earmark.sum()
                    )
                    < 0.005
                )
        for seg in [1, 2]:
            for arm in [
                "M2_liq",
                primary.replace("full", "raw"),
                primary.replace("full", "sub"),
                primary,
            ]:
                base = arm == "M2_liq"
                d = (
                    OUT / "books" / arm / str(cap) / str(seg)
                    if base
                    else OUT / "arms" / arm / str(cap) / "base/0" / str(seg)
                )

                def read(name):
                    return pd.read_parquet(d / (name + ".parquet"))

                o = read("orders")
                alloc = read("allocations")
                events = read("actions")
                target = read("targets" if base else "selections").rename(
                    columns={"planned_cny": "ideal"}
                )
                # Opening custody includes the morning's conversions and listed shares.
                changes = (
                    pd.concat(
                        [
                            alloc[["i", "j", "phase", "flow"]],
                            events[
                                events.kind.isin(
                                    ["conversion_in", "conversion_out", "listed_shares"]
                                )
                            ][["i", "j", "phase", "amount"]].rename(
                                columns={"amount": "change"}
                            ),
                            target[["i", "j", "phase"]],
                        ]
                    )
                    .groupby(["phase", "j", "i"])[["flow", "change"]]
                    .sum()
                    .reset_index()
                )
                changes["open_qty"] = (changes.flow + changes.change).groupby(
                    [changes.phase, changes.j]
                ).cumsum() - changes.flow
                selected = target.merge(changes, validate="1:1").merge(
                    o[["i", "j", "price"]], on=["i", "j"], validate="m:1"
                )
                assert len(selected) == len(target)
                for label, mask, omask in [
                    ("lt100", selected.price < 100, o.price < 100),
                    ("ge100", selected.price >= 100, o.price >= 100),
                ]:
                    sl = selected[mask & (selected.open_qty == 0)]
                    orders = o[omask]
                    new_zero = sl[sl.flow == 0]
                    traded = orders[orders.external != 0]
                    traded_amount = traded.external.abs() * traded.price
                    variable = (
                        np.floor(traded_amount * 0.0003 * 100 + 0.500000001) / 100
                    )
                    rows.append(
                        dict(
                            capital=cap,
                            arm=arm,
                            segment=seg,
                            open_price_bucket=label,
                            new_seats=len(sl),
                            zero_fill_new_seats=len(new_zero),
                            zero_fill_new_seat_plan=new_zero.ideal.sum(),
                            external_trades=len(traded),
                            minimum_triggers=(variable < 5).sum(),
                            commission_floor_premium=(
                                traded.commission - variable
                            ).sum(),
                            commission_paid=traded.commission.sum(),
                            gross_plan=orders.plan.sum(),
                            matched=orders.matched.sum(),
                        )
                    )
    pd.DataFrame(rows).to_csv(OUT / "high_price_seats.csv", index=False)
    pd.DataFrame(transfer).to_csv(OUT / "continuous_bridge.csv", index=False)


if __name__ == "__main__":
    run()

"""Check frozen inputs and result contracts before sealing the execution bundle."""

import csv
import hashlib
import json
import os
import re
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parents[1]
BASE = HERE.parent
RESULTS = HERE / "results"
MANIFEST = HERE / "artifact_sha256.csv"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_frozen_inputs():
    sealed = set()
    for receipt in (
        BASE / "registration.sha256",
        BASE / "revisions/followup/2/registration.sha256",
    ):
        for line in receipt.read_text().splitlines():
            expected, name = line.split(maxsplit=1)
            path = (BASE / name).resolve()
            assert digest(path) == expected, name
            sealed.add(path)
        sealed.add(receipt)
    with (BASE / "artifact_sha256.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        path = BASE / row["path"]
        assert (
            path.stat().st_size == int(row["bytes"]) and digest(path) == row["sha256"]
        ), path
    sealed.add(BASE / "artifact_sha256.csv")
    return sealed, len(rows)


def run():
    sealed, inherited = check_frozen_inputs()

    def read(name):
        return pd.read_csv(RESULTS / (name + ".csv"))

    reg = pd.read_csv(HERE / "run_register.csv")
    assert reg.id.is_unique and set(reg.id) == set(
        "A-EXEC B-LOCAL C-ENH C-HEDGE C-DEF C-FAST C-ABS".split()
    )
    assert all((HERE / path).is_file() for path in reg.evidence)
    for link in re.findall(r"\]\(([^)]+)\)", (HERE / "REPORT.md").read_text()):
        assert (
            link.startswith("https://")
            or (HERE / link).exists()
            or HERE / link == MANIFEST
        ), link
    assert (
        read("E_acceptance").passed.sum() == 9
        and read("executor_extended_checks").passed.sum() == 7
    )
    checks = read("execution_checks")
    assert (
        len(checks) == 240
        and checks.error.max() < 1e-8
        and (checks.days == checks.expected).all()
    )
    stock = read("periods")
    assert len(stock) == 408 and not stock.duplicated(["fee", "arm", "scope"]).any()
    stocks = list((RESULTS / "books").glob("*/*/*_orders.parquet"))
    assert len(stocks) == 336 and all(
        p.with_name(p.name.replace("_orders", "")).is_file() for p in stocks
    )
    futures = read("hedge_accounts")
    assert (
        len(futures) == 72 and futures.solvent.all() and futures.ending_qty.eq(0).all()
    )
    assert len(list((RESULTS / "hedge").glob("*/*/*.parquet"))) == 3 * len(futures)
    assert len(read("warmup_60")) == 60 and read("ols").valid.eq(10000).all()
    active = (
        read("contrasts").query("fee == 'paper'").set_index(["contrast", "segment"])
    )
    assert active.loc[("B11 - E1", "seg2"), "bp"] < 0
    for arm in ["C1 - index", "B10 - index"]:
        assert (
            active.loc[(arm, "all"), "lo"] > 0
            and active.loc[(arm, "all"), "months"] == 67
        )
        assert min(active.loc[(arm, seg), "bp"] for seg in ["seg1", "seg2"]) > 0
    weak = read("weak_year_verdicts").query("fee == 'paper'").set_index("arm")
    for arm in ["fast", "dynamic", "defense"]:
        assert weak.at[arm, "eligible"] and weak.at[arm, "nonnegative_each"] == False
    assert not weak.at["defense_strict", "eligible"]
    assert len(read("turnover_gaps").query("treatment == 'unknown'")) == 21
    assert len(pd.read_csv(BASE / "outputs/forward_seals.csv")) == 0
    metrics = dict(
        registrations=7,
        prior_artifacts_verified=inherited,
        stock_book_pairs=len(stocks),
        stock_periods=len(stock),
        futures_periods=len(futures),
        frozen_checks=9,
        extended_checks=7,
        bootstrap_draws=10000,
        complete_months=[49, 18],
        forward_seals=0,
        history_end="2026-10-12",
    )
    (HERE / "verification.json").write_text(json.dumps(metrics, indent=2) + "\n")
    topic = BASE.parents[2]
    sealed.update((topic / "src/afml_big_winner/backtest").glob("*.py"))
    sealed.add(topic / "src/afml_big_winner/backtest/staggered.cpp")
    upstream = BASE.parent
    ep44 = next(upstream.glob("44_*/outputs"))
    for name in [
        "features/r78/300.parquet",
        "features/alpha101/300.parquet",
        "features/r78/states.parquet",
        "signals/alpha101/h5/models.json",
        "signals/alpha101/h5/daily_training_factor_ic.parquet",
    ]:
        sealed.add(ep44 / name)
    private = next(upstream.glob("36_*/private"))
    sealed.update(private / name for name in ["qfq_close.parquet", "industry.parquet"])
    fund = next(upstream.glob("43_*/outputs"))
    sealed.add(fund / "fundamental/strict/panel.parquet")
    for pattern in ["income_vip_*", "cashflow_vip_*", "balancesheet_vip_*"]:
        sealed.update((fund / "sources").glob(pattern + ".parquet"))
    for sym in pd.read_parquet(
        RESULTS / "defensive_inputs.parquet", columns=["instrument"]
    ).instrument.unique():
        cap = fund / "sources" / f"cap_{sym}.parquet"
        if cap.is_file():
            sealed.add(cap)
    sealed.update(
        p
        for p in HERE.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p != MANIFEST
    )
    with MANIFEST.open("w") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["path", "bytes", "sha256"])
        for p in sorted(sealed):
            writer.writerow([os.path.relpath(p, HERE), p.stat().st_size, digest(p)])
    print(json.dumps(metrics), len(sealed), "fingerprints")


if __name__ == "__main__":
    run()

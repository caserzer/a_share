"""Independent finish gate for all nominal rows, shards, booked earmarks and manifests."""

from grid51 import *
from diagnostics51 import PARENT
from collections import Counter
import multiprocessing as mp


def verify_one(key):
    p = OUT / key
    r = json.loads((p / "receipt.json").read_text())
    assert (
        r["key"] == key
        and r["registration"] == registration
        and r["inputs"] == fingerprint
    )
    source = r.get("ledger_source")
    for file, sha in r["files"].items():
        if source and file != "corridor.parquet":
            assert sha == source_hash[source][file]
        else:
            assert digest(p / file) == sha, (key, file)
    c = ledger(key, "corridor")
    if source:
        assert (
            len(c) == 1391
            and c.trigger.sum() == c.withheld_cents.sum() == c.outside.sum() == 0
        )
    else:
        s = ledger(key, "sleeves")
        t = ledger(key, "transfers")
        n = int(s.p.max()) + 1
        rs = r["params"].get("rs", 5)
        locked = np.zeros((1391, n), dtype="int64")
        for tr in t.itertuples():
            date = tr.i - int(c.i.iloc[0])
            sleeve = tr.p
            if tr.event == "released":
                locked[date, sleeve] -= tr.cents
            else:
                assert tr.event == "withheld"
                dest = range(rs, n) if sleeve < rs else range(rs)
                q, rem = divmod(tr.cents, len(dest))
                for i, idx in enumerate(dest):
                    locked[date, idx] += q + (i < rem)
        assert np.array_equal(
            locked.cumsum(axis=0).ravel(),
            np.rint(s.earmark.to_numpy() * 100).astype(int),
        )
    if r["params"]["policy"] != "drift":
        target = r["params"]["target"]
        # All shares are integer percentages. Round the exact target (cents) half even.
        rr, hh = c.ridge_cents.to_numpy(), c.h5_cents.to_numpy()
        q, rem = np.divmod((rr + hh) * (100 - target), 100)
        dev = rr - (q + ((rem > 50) | ((rem == 50) & (q % 2 == 1))))
        w = c.width.to_numpy(dtype=float)
        ratio = rr / (rr + hh)
        outside = (ratio <= (100 - np.minimum(100, target + w)) / 100) | (
            ratio >= (100 - np.maximum(0, target - w)) / 100
        )
        assert np.array_equal(outside, c.outside)
        if not source:
            old_direction = None
            remaining = 0
            for row in c.itertuples():
                idx = row.Index
                after = remaining - row.withheld_cents
                assert after >= 0
                direction = old_direction if after else None
                ordinary = idx < len(c) - 1
                center = (100 - target) / 100
                if ordinary and (
                    (direction == "ridge_to_h5" and ratio[idx] <= center)
                    or (direction == "h5_to_ridge" and ratio[idx] >= center)
                ):
                    direction, after = None, 0
                if ordinary and direction is None and outside[idx] and dev[idx]:
                    direction = "ridge_to_h5" if dev[idx] > 0 else "h5_to_ridge"
                    after = abs(dev[idx])
                trigger = bool(
                    ordinary
                    and direction
                    and (direction != old_direction or remaining == row.withheld_cents)
                )
                assert (direction, after, trigger) == (
                    row.direction,
                    row.remaining_cents,
                    row.trigger,
                ), (key, row.i)
                old_direction, remaining = direction, after
    assert r["audit"]["shares"] == 0 and max(r["audit"].values()) < 0.005
    return r["audit"]


def run():
    global registration, fingerprint, source_hash
    registration = digest(ROOT / "registration.sha256")
    fingerprint = digest(EP50 / "followup_r1/results/F0/input_hashes.csv")
    source_hash = {
        gridkey(a): json.loads((OUT / gridkey(a) / "receipt.json").read_text())["files"]
        for a in band.grid()
        if a.policy == "drift"
    }
    grid = pd.read_parquet(OUT / "grid_metrics.parquet")
    assert (
        len(grid) == 10506
        and grid.key.nunique() == 10202
        and grid.full_valuations.eq(1392).all()
    )
    assert grid[["IR", "full_depth", "net", "relative_depth"]].notna().all().all()
    diag = list(band.diagnostic_arms())
    d = pd.read_csv(OUT / "diagnostic_results.csv")
    assert len(d[d.stage == "D1"]) == len(d[d.stage == "D2"]) == 24
    bridge = pd.read_csv(OUT / "drawdown_bridge.csv")
    assert len(bridge) == 20 and bridge.closure.abs().max() < 1e-12
    assert len(pd.read_csv(OUT / "cap_checks.csv")) == 20
    keys = (
        set(grid.key)
        | {diagkey(a, c) for _, a in diag for c in (False, True)}
        | {"frequency/p0", "frequency/p1"}
    )
    with mp.get_context("fork").Pool(10) as pool:
        audits = pd.DataFrame(
            list(pool.imap_unordered(verify_one, sorted(keys), chunksize=8))
        )
    k = pd.read_csv(OUT / "paired_contrasts.csv")
    assert len(k) == 8 and k.months.eq(68).all()
    f = pd.read_csv(OUT / "F0/parity.csv")
    assert f.key.nunique() == 6 and f.max_error.max() == 0
    industry = pd.read_csv(OUT / "attribution/audit.csv")
    assert (
        len(industry) == 41
        and industry.share_error.max() == 0
        and industry.daily_money_error.max() < 0.005
    )
    stages = {
        "F0": "6 EP50 controls and 1001 original EP48 days",
        "W1": "102 drift, 5202 fixed nominal",
        "W2": "5202 adaptive nominal plus 2 independent frequency controls",
        "D1": "12 original + 12 capped",
        "D2": "12 original + 12 capped",
        "D3": "20 unique original/capped pairs",
    }
    jsonwrite(
        OUT / "completion.json",
        dict(
            status="complete",
            stages=stages,
            grid_nominal=len(grid),
            grid_canonical=grid.key.nunique(),
            physical_daily_grid_ledgers=grid.measured_key.nunique(),
            independent_no_touch_ledgers=grid.key.nunique()
            - grid.measured_key.nunique(),
            validated_shards=len(keys),
            registration_sha256=registration,
            input_inventory_sha256=fingerprint,
            audit_maxima=audits.max().to_dict(),
            attribution_max_daily_error_CNY=industry.daily_money_error.max(),
            live_status="blocked_missing_intraday_execution_evidence",
        ),
    )


if __name__ == "__main__":
    run()

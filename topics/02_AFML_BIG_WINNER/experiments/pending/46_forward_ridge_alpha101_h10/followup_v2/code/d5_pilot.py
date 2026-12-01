from base import *
import json
from concurrent.futures import ThreadPoolExecutor
import filing_inventory as provider


def run():
    g = (
        pd.read_parquet(E45 / "followup_r2/results/defensive_inputs.parquet")
        .query("weak and beta < .7")
        .copy()
    )
    g = g[g.signal_date.dt.year == 2022]
    assert len(g) == 13064 and not g.duplicated(["signal_date", "instrument"]).any()
    ep = pd.read_parquet(
        E43 / "outputs/fundamental/strict/panel.parquet",
        columns=["signal_date", "instrument", "EP"],
    )
    g = g.merge(ep.rename(columns={"EP": "cert_E_P"}), how="left", validate="1:1")
    assert not g.cert_E_P.notna().any()
    provider.DEST = OUT / "D5/source"
    provider.DEST.mkdir(parents=True, exist_ok=True)
    provider.org_ids = {
        v["code"]: v["orgId"]
        for v in json.loads(
            (E43 / "outputs/fundamental/originals/directory.json").read_text()
        )["stockList"]
    }
    issuers = sorted(g.instrument.unique())
    # Exactly one catalogue test per issuer. Reuse the prior hashed successful pages.
    previous = json.loads(
        (RESULT / "disclosures/financial/index_receipts.json").read_text()
    )
    cache = {r["instrument"]: r for r in previous if r["status"] == "catalogued"}
    todo = [i for i in issuers if i not in cache]
    with ThreadPoolExecutor(4) as pool:
        records = list(pool.map(provider.fetch, todo))
    records += [dict(cache[i], reused=True) for i in issuers if i in cache]
    assert len(records) == len(issuers)
    (provider.DEST / "receipts.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=1)
    )
    available = {r["instrument"] for r in records if r["status"] == "catalogued"}
    g["chain_candidate"] = g.instrument.isin(available)
    save(
        "D5/eligible.parquet",
        g[["signal_date", "instrument", "cert_E_P", "chain_candidate"]],
    )
    save(
        "D5/directory_stage.csv",
        pd.DataFrame(
            [
                dict(
                    eligible=len(g),
                    issuers=len(issuers),
                    retried=len(todo),
                    catalogued=len(available),
                    certified_at_directory_stage=0,
                    directory_only_ceiling=int(g.chain_candidate.sum()),
                    directory_only_fraction=g.chain_candidate.mean(),
                    pass_gate=False,
                    cutoff=0.85,
                )
            ]
        ),
    )


if __name__ == "__main__":
    run()

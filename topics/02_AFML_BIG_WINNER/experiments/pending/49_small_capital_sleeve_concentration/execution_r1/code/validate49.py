import json
import multiprocessing as mp
import pandas as pd
from inputs49 import OUT, parent, verify, ROOT
from run49 import matrix
from audit49 import audit_book


def audit(spec):
    arm, cap, seg, phase, variant = spec
    p = OUT / "arms" / arm / str(cap) / variant / str(phase) / str(seg)
    info = json.loads((p / "status.json").read_text())
    assert info["status"] == "complete", info
    try:
        return audit_book(m, p, info)
    except Exception as exc:
        raise RuntimeError(str(p)) from exc


if __name__ == "__main__":
    verify.verify(ROOT / "registration.sha256")
    verify.verify_baseline_replay(OUT)
    m = parent.Market("300")
    with mp.get_context("fork").Pool(8) as pool:
        audits = pool.map(audit, list(matrix()), chunksize=1)
    pd.DataFrame(audits).to_csv(OUT / "accounting_audit.csv", index=False)
    print(len(audits), "book reconciliations passed")

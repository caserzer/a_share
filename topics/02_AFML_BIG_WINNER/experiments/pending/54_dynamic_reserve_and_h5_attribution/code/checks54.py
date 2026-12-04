"""Pre-registered comparison keys and September replay acceptance checks."""

from itertools import product

import pandas as pd


def ten_reference_pairs(config, reconciled):
    """Expand (account, phase) receipts. A triggered account must have both phases."""
    reconciled = set(reconciled)
    phases = config["history"]["phases"]
    ten = {name for name in config["conditional"] if name.startswith("TEN_")}
    names = {n for n, p in reconciled if n in ten}
    expected = set(product(names, phases))
    if expected != {(n, p) for n, p in reconciled if n in ten}:
        raise ValueError("A ten-sleeve contrast requires both reconciled phases")
    refs = config["statistics"]["ten_external_pairs"]["references"]
    return [(n, ref, p) for n in sorted(names) for ref in refs for p in phases]


def september_rank_parity(sealed, replay, config):
    """Audit all EP48 common-pool rows, including ineligible stocks, in the signed overlap."""
    start, end = map(pd.Timestamp, config["extension"]["parity"]["window"])
    keys = ["signal_date", "instrument", "entry_idx"]
    ranks = ["r", "q", "ami_ok", "adv_ok"]

    def in_window(frame):
        frame = frame[keys + ranks].copy()
        frame["signal_date"] = pd.to_datetime(frame.signal_date)
        frame = frame.loc[frame.signal_date.between(start, end)]
        if frame[keys].isna().any().any() or frame.duplicated(keys[:2]).any():
            raise ValueError("Invalid or duplicate date-security key in September replay")
        return frame.set_index(keys).sort_index()

    base, new = in_window(sealed), in_window(replay)
    common = base.index.intersection(new.index)
    missing, extra = base.index.difference(new.index), new.index.difference(base.index)
    counts = {"sealed_rows": len(base), "missing_keys": len(missing), "extra_keys": len(extra)}
    details = [(date, code, entry, reason, None, None) for reason, ids in
               (("missing_key", missing), ("extra_key", extra)) for date, code, entry in ids]
    left, right = base.loc[common], new.loc[common]
    for field in ranks:
        equal = left[field].eq(right[field]).fillna(False) & left[field].notna() & right[field].notna()
        counts[field + "_differences"] = int((~equal).sum())
        for key in left.index[~equal]:
            details.append((*key, field, left.at[key, field], right.at[key, field]))
    passed = len(base) > 0 and all(v == 0 for k, v in counts.items() if k != "sealed_rows")
    return ("PASS" if passed else "BLOCKED_DATA"), counts, pd.DataFrame(details, columns=[*keys, "difference", "sealed", "replay"])

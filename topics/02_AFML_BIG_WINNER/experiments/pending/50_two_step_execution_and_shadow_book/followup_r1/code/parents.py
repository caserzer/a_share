"""Run the frozen 15-sleeve ledger. Extract an event journal independently of balance deltas."""

from collections import defaultdict
import multiprocessing as mp
import sys
from runtime50f import OUT, env, np, pd, save, issue_event, receiver_tranches

sys.path.insert(0, str(env.EP48 / "followup_r1/code"))
import state_books as st


def run(task):
    cap, mode, segment = task
    a, b = st.DAYS.get_indexer(
        pd.to_datetime(["2021-01-11", "2025-03-03" if segment else "2026-10-12"])
    )
    st.CAP = cap
    x = st.Ledger("M2_liq", a, b)
    journal, sleeves, positions, daily, transfers, monitor = [], [], [], [], [], []
    payments, listings = defaultdict(list), defaultdict(list)
    detailed = cap == 5000000 and not segment
    for i in range(a, b + 1):
        old = x.transfer
        log_start = len(x.logs)

        def event(kind, p, j=-1, quantity=0, price=0.0, fee=0.0, amount=0.0):
            journal.append((i, len(journal), p, j, kind, quantity, price, fee, amount))

        if detailed:
            if i in st.m.conversions:
                oldj, newj, ratio = st.m.conversions[i]
                v = x.pos[:, oldj].copy()
                if v.sum():
                    q = st.parent.allocate(int(np.floor(v.sum() * ratio + 1e-8)), v)
                    for p in np.flatnonzero(v):
                        event("conversion", p, oldj, -int(v[p]))
                        if q[p]:
                            event("conversion", p, newj, int(q[p]))
            for j, record, div, pay, ratio, listing in st.m.actions.get(i, []):
                owners = x.record.get((record, j))
                if owners is None or not owners.any():
                    continue
                if div:
                    v = owners * div
                    for p in np.flatnonzero(v):
                        event("dividend_entitlement", p, j, amount=v[p])
                    payments[pay].append((j, v))
                if ratio:
                    q = st.parent.allocate(
                        int(np.floor(owners.sum() * ratio + 1e-8)), owners
                    )
                    for p in np.flatnonzero(q):
                        event("share_entitlement", p, j, int(q[p]))
                    listings[listing].append((j, q))
            for j, q in listings.pop(i, []):
                for p in np.flatnonzero(q):
                    event("listing", p, j, int(q[p]))
        row, trades = x.step(i, policy=mode, audit=detailed)
        daily.append(row)
        sent = 0
        for _, kind, p, amt in x.logs[log_start:]:
            if kind == "unlock":
                transfers.append((i, p, "release", amt))
                if detailed:
                    event("release", p, amount=amt / 100)
            else:
                sent += amt
                transfers.append((i, p, "transfer_out", amt))
                if detailed:
                    event("transfer_out", p, amount=amt / 100)
                for dest, n in receiver_tranches(p, amt, 10, 5):
                    transfers.append((i, dest, "earmark_in", n))
                    if detailed:
                        event("earmark_in", dest, amount=n / 100)
        monitor.append(
            (
                i,
                row["date"],
                row["ridge_nav"] / row["nav"],
                x.transfer.direction,
                x.transfer.remaining_cents,
                bool(i < b and issue_event(old, x.transfer, sent)),
                sent,
            )
        )
        if detailed:
            for _, p, j, _, q, ext, px, fee in trades:
                event("trade", p, j, int(q), px, fee)
            for j, v in payments.pop(i, []):
                for p in np.flatnonzero(v):
                    event("dividend_payment", p, j, amount=v[p])
            ph, js = np.where(x.pos + x.pending > 0)
            mark = st.m.op[i] if i == b else st.m.cl[i]
            val = np.bincount(
                ph, weights=(x.pos[ph, js] + x.pending[ph, js]) * mark[js], minlength=15
            )
            locked = x.transfer.ridge_earmarked_cents + x.transfer.h5_earmarked_cents
            sleeves.extend(
                (i, p, x.cash[p], locked[p] / 100, x.claims[p], val[p])
                for p in range(15)
            )
            positions.extend(
                (i, p, j, int(x.pos[p, j]), int(x.pending[p, j]))
                for p, j in zip(ph, js)
            )
    root = OUT / "F0"
    prefix = (
        "replay_5m_drift_seg1"
        if segment
        else f"M2_liq_5000000_{mode}"
        if detailed
        else f"replay_20m_{mode}"
    )

    def write(name, rows, cols):
        save(
            pd.DataFrame(rows, columns=cols.split()), root / f"{prefix}_{name}.parquet"
        )

    save(pd.DataFrame(daily), root / f"{prefix}_daily.parquet")
    if not segment:
        write("transfers", transfers, "i sleeve event cents")
        write(
            "corridor",
            monitor,
            "i date ridge_weight direction remaining_cents trigger withheld_cents",
        )
    if detailed:
        write(
            "events",
            journal,
            "i event_no sleeve j kind quantity price_CNY fee_CNY amount_CNY",
        )
        write("sleeves", sleeves, "i sleeve cash earmarked receivable stock_value")
        write("positions", positions, "i sleeve j shares pending")
    print(prefix, len(daily), flush=True)


if __name__ == "__main__":
    st.m = st.parent.Market("300")
    st.groups = st.parent.frames(st.m)
    st.records = defaultdict(set)
    last = {}
    for i, acts in st.m.actions.items():
        for j, r, *_ in acts:
            st.records[r].add(j)
            last[r, j] = max(i, last.get((r, j), -1))
    st.expire = defaultdict(list)
    for key, i in last.items():
        st.expire[i].append(key)
    tasks = [
        (cap, mode, False) for cap in (5000000, 20000000) for mode in ("drift", "band")
    ]
    with mp.get_context("fork").Pool(5) as pool:
        pool.map(run, tasks + [(5000000, "drift", True)])

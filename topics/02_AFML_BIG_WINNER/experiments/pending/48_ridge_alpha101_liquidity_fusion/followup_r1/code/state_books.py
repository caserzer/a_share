"""Stateful execution for continuous books and cloned macro-switch counterfactuals."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import multiprocessing as mp
import pickle
from common48f import *
from replay_books import layout
from macro_states import build


class Ledger:
    def __init__(self, arm, a, b):
        self.arm, self.a, self.b = arm, a, b
        self.hs, self.cash = layout(arm, CAP)
        self.pos = np.zeros((len(self.hs), len(m.symbols)))
        self.pending = self.pos.copy()
        self.due = self.pos.astype(int)
        self.claims = self.cash * 0
        self.record = {}
        self.pay = defaultdict(list)
        self.listings = defaultdict(list)
        self.transfer = CorridorTransferState(None)
        self.nav = CAP
        self.ridge_nav = self.cash[:10].sum()
        self.logs = []

    def step(self, i, *, refresh=False, policy="none", audit=False):
        arm = self.arm
        date = str(DAYS[i].date())
        px = m.op[i]
        pos, due, cash, pending = self.pos, self.due, self.cash, self.pending
        if i in m.conversions:
            old, new, ratio = m.conversions[i]
            shares = pos[:, old].copy()
            if shares.sum():
                pos[:, new] += parent.allocate(
                    int(np.floor(shares.sum() * ratio + 1e-8)), shares
                )
                pos[:, old] = 0
                due[:, new] = np.where(
                    shares > 0, np.maximum(due[:, new], due[:, old]), due[:, new]
                )
        mark = px if i == self.b else m.cl[i]
        for j in np.flatnonzero((pos + pending).sum(0)):
            if (
                j not in m.sourced
                or (i, j) in m.unresolved
                or (m.factor_jump[i, j] and (i, j) not in m.covered | m.rights)
                or not np.isfinite(px[j] + mark[j])
            ):
                raise ValueError(("unresolved holding", arm, date, m.symbols[j]))
        for j, r, div, pay, ratio, listing in m.actions.get(i, []):
            owners = self.record.get((r, j))
            if owners is None or not owners.sum():
                continue
            if div:
                val = owners * div
                self.claims += val
                self.pay[pay].append(val)
            if ratio:
                val = parent.allocate(
                    int(np.floor(owners.sum() * ratio + 1e-8)), owners
                )
                pending[:, j] += val
                self.listings[listing].append((j, val))
        for j, val in self.listings.pop(i, []):
            pos[:, j] += val
            pending[:, j] -= val
        active = [(i - self.a) % 10, 10 + (i - self.a) % 5]

        def earmarks():
            return (
                np.array(
                    self.transfer.ridge_earmarked_cents
                    + self.transfer.h5_earmarked_cents
                )
                / 100
            )

        if policy != "none":
            pre = cash.sum() + sum(earmarks())
            for leg, p, h in zip(["ridge", "h5"], active, [10, 5]):
                if i + h <= self.b and i in groups:
                    self.transfer, release = release_earmark_at_rotation(
                        self.transfer, leg, p if h == 10 else p - 10
                    )
                    cash[p] += release / 100
                    if release:
                        self.logs.append((i, "unlock", p, release))
            assert abs(cash.sum() + sum(earmarks()) - pre) < 1e-6
        name = "M2_liq" if arm.startswith("H5_liq") else arm
        opts = (px, m.buy[i], m.sell[i], date)
        g = groups.get(i)
        if not refresh:
            _, intents, goals, _ = parent.plan_open(
                name,
                self.hs,
                i,
                self.a,
                self.b,
                g,
                pos,
                due,
                cash,
                self.claims,
                pending,
                *opts,
            )
        else:
            # All listed inventory was held before this open or became sellable today.
            # Preserve the original phase calendar including the final feasible expiry.
            intents = defaultdict(lambda: np.zeros(len(self.hs)))
            goals = {}
            for p, h in enumerate(self.hs):
                phase = p - 10 if p >= 10 else p
                left = (phase - (i - self.a)) % h or h
                renew_end = i + left
                _, part, cg, _ = parent.plan_open(
                    name,
                    np.array([h]),
                    i,
                    i,
                    i + h if renew_end <= self.b else i,
                    g,
                    pos[p : p + 1],
                    np.minimum(due[p : p + 1], i),
                    cash[p : p + 1],
                    self.claims[p : p + 1],
                    pending[p : p + 1],
                    *opts,
                )
                # When a new holding cannot mature by the terminal open keep ordinary exit schedule.
                if renew_end > self.b:
                    part = {
                        j: np.array([-pos[p, j]])
                        for j in np.flatnonzero((pos[p] > 0) & (due[p] <= i))
                    }
                for j, v in part.items():
                    intents[j][p] = v[0]
                goals.update(
                    {(p, j): (*v[:2], renew_end, *v[3:]) for (_, j), v in cg.items()}
                )

        def fill():
            return parent.clear(intents, pos, cash, *opts[:3], m.star, date, m.symbols)

        after, fills, _ = fill()
        if policy != "none" and self.transfer.direction is not None and g is not None:
            p = active[0 if self.transfer.direction == "ridge_to_h5" else 1]
            if i + self.hs[p] <= self.b:
                request = self.transfer.remaining_cents / 100
                buys = sum(max(0, v[p]) * px[j] for j, v in intents.items() if v[p] > 0)
                if request > after[p] and buys > 0:
                    scale = max(0, 1 - (request - after[p]) / buys)
                    for v in intents.values():
                        if v[p] > 0:
                            v[p] *= scale
                    after, fills, _ = fill()
                prior = after.sum() + earmarks().sum()
                self.transfer, sent, tranche = withhold_and_split_tranche(
                    self.transfer, max(0, int(np.floor(after[p] * 100 + 1e-8)))
                )
                after[p] -= sent / 100
                assert (
                    sent == sum(tranche)
                    and abs(after.sum() + earmarks().sum() - prior) < 1e-6
                )
                if sent:
                    self.logs.append((i, "transfer", p, sent))
        fee = buy = sell = 0.0
        trades = []
        for j, (flow, ext, fees, pfee) in fills.items():
            pos[:, j] += flow
            qty = ext.sum()
            fee += sum(fees)
            buy += max(0, qty) * px[j]
            sell += max(0, -qty) * px[j]
            if audit and (np.any(flow) or qty):
                for p in np.flatnonzero(flow):
                    trades.append(
                        (i, p, j, m.symbols[j], flow[p], ext[p], px[j], pfee[p])
                    )
        for (p, j), (_, _, mat, _, _) in goals.items():
            if pos[p, j] > 0 and (
                m.sell[i, j]
                or due[p, j] <= i
                and self.hs[p] == 5
                or j in fills
                and fills[j][0][p] > 0
            ):
                due[p, j] = mat
        for val in self.pay.pop(i, []):
            after += val
            self.claims -= val
        self.cash = after
        for j in records.get(i, []):
            self.record[i, j] = pos[:, j].copy()
        # Expired dividend records have no future effect and need not be copied into later clones.
        for key in expire.get(i, []):
            self.record.pop(key, None)
        assert (
            after.min() >= -1e-6
            and pos.min() >= 0
            and np.array_equal(pos, np.rint(pos))
        )
        ph, js = np.where(pos + pending > 0)
        assert np.isfinite(mark[js]).all()
        value = np.bincount(
            ph,
            weights=(pos[ph, js] + pending[ph, js]) * mark[js],
            minlength=len(self.hs),
        )
        phase_nav = value + after + self.claims
        if policy != "none":
            phase_nav += earmarks()
        nav = phase_nav.sum()
        prior_nav = self.nav
        self.nav = nav
        self.ridge_nav = phase_nav[:10].sum()
        if policy != "none" and i < self.b:
            trigger = "monitor"
            if policy == "band":
                trigger = "band"
            if (policy == "annual" and DAYS[i + 1].year != DAYS[i].year) or (
                policy == "cut" and i == cut - 1
            ):
                trigger = "scheduled"
            self.transfer = evaluate_corridor_close(
                self.transfer,
                round(self.ridge_nav * 100),
                round((nav - self.ridge_nav) * 100),
                trigger=trigger,
            )
        return dict(
            i=i,
            date=date,
            nav=nav,
            prior_nav=prior_nav,
            cash=after.sum() + (earmarks().sum() if policy != "none" else 0),
            stock_value=value.sum(),
            receivable=self.claims.sum(),
            ridge_nav=self.ridge_nav,
            fee=fee,
            buy=buy,
            sell=sell,
            gross_pnl=nav - prior_nav + fee,
            earmarked=earmarks().sum(),
            remaining_cents=self.transfer.remaining_cents,
        ), trades


def fork_digest(x):
    return hashlib.sha256(
        pickle.dumps(
            (
                x.pos,
                x.pending,
                x.due,
                x.cash,
                x.claims,
                x.record,
                x.pay,
                x.listings,
                x.transfer,
                x.nav,
                x.ridge_nav,
                x.hs,
                x.a,
                x.b,
            ),
            protocol=5,
        )
    ).hexdigest()


def boundary_components(x, i):
    fields = dict(
        listed=x.pos,
        pending=x.pending,
        due=x.due,
        phase=(i - x.a) % x.hs,
        cash=x.cash,
        receivables=x.claims,
        entitlement_owners=x.record,
        future_cash_payments=x.pay,
        scheduled_listings=x.listings,
        earmarks_ridge=x.transfer.ridge_earmarked_cents,
        earmarks_h5=x.transfer.h5_earmarked_cents,
        instruction=(x.transfer.direction, x.transfer.remaining_cents),
        combined_nav=x.nav,
        ridge_nav=x.ridge_nav,
        h5_nav=x.nav - x.ridge_nav,
    )
    return [
        dict(
            i=i, field=k, sha256=hashlib.sha256(pickle.dumps(v, protocol=5)).hexdigest()
        )
        for k, v in fields.items()
    ]


def continuous(task):
    arm, policy = task
    a, b = DAYS.get_indexer(
        pd.to_datetime([parent.SEG["300"][0][0], parent.SEG["300"][1][1]])
    )
    x = Ledger(arm, a, b)
    rows = []
    boundary = []
    trades = []
    component_rows = []
    for i in range(a, b + 1):
        if policy == "cut" and i == cut - 1:
            # Fork after this exact close and before issuing the sole transfer instruction.
            row, _ = x.step(i, policy="drift")
            rows.append(row)
            x = deepcopy(x)
            boundary.append((i, fork_digest(x)))
            component_rows = boundary_components(x, i)
            x.transfer = evaluate_corridor_close(
                x.transfer,
                round(x.ridge_nav * 100),
                round((x.nav - x.ridge_nav) * 100),
                trigger="scheduled",
            )
            rows[-1]["remaining_cents"] = x.transfer.remaining_cents
        else:
            row, execs = x.step(i, policy=policy, audit=i == cut)
            rows.append(row)
            trades.extend(execs)
            if i == cut - 1:
                boundary.append((i, fork_digest(x)))
                component_rows = boundary_components(x, i)
        if i == cut - 1:
            ph, js = np.where(x.pos + x.pending > 0)
            save(
                pd.DataFrame(
                    dict(
                        phase=ph,
                        j=js,
                        shares=x.pos[ph, js],
                        pending=x.pending[ph, js],
                        due=x.due[ph, js],
                    )
                ),
                "R1_2/" + arm + "_" + policy + "/boundary_holdings.parquet",
            )
            save(
                pd.DataFrame(
                    dict(phase=np.arange(len(x.hs)), cash=x.cash, claims=x.claims)
                ),
                "R1_2/" + arm + "_" + policy + "/boundary_cash.csv",
            )
    path = "R1_2/" + arm + "_" + policy + "/"
    save(pd.DataFrame(rows), path + "daily.parquet")
    save(pd.DataFrame(component_rows), path + "boundary_components.csv")
    save(
        pd.DataFrame(boundary, columns=["i", "pre_instruction_state_sha256"]),
        path + "boundary.csv",
    )
    save(
        pd.DataFrame(
            trades, columns="i phase j instrument flow external price fee".split()
        ),
        path + "boundary_trades.csv",
    )
    save(
        pd.DataFrame(x.logs, columns="i event phase cents".split()),
        path + "transfers.csv",
    )


def shadow(task):
    arm, seg = task
    d = pd.read_parquet(book(arm, CAP, seg) / "daily.parquet").set_index("i")
    a, b = d.index[[0, -1]]
    x = Ledger(arm, a, b)
    rows = []
    switches = {}
    for axis in ["amount", "disp"]:
        # Include first ordinary close as an anchor for a switch occurring on day two.
        sessions = regime_switch_sessions(
            states.loc[a : b - 1, axis + "_state"].tolist()
        )
        for s in sessions:
            if a + s.session == a:
                continue
            switches.setdefault(a + s.session, []).append(
                (
                    axis,
                    a + s.event_start,
                    a + s.cluster_start,
                    s.origin,
                    s.destination,
                    s.lag,
                )
            )
    clones = {}
    for i in range(a, b + 1):
        for axis, start, *_ in switches.get(i, []):
            if i == start:
                clones[axis] = deepcopy(x)
        r, _ = x.step(i)
        assert abs(r["nav"] - d.at[i, "nav"]) < 0.005, (arm, seg, i, r, d.loc[i])
        for axis, start, cluster, origin, dest, lag in switches.get(i, []):
            v, _ = clones[axis].step(i, refresh=i == start)
            row = dict(
                axis=axis,
                i=i,
                date=r["date"],
                origin=origin,
                destination=dest,
                event=start,
                cluster=cluster,
                lag=lag,
            )
            for tag, t in [("ordinary", r), ("immediate", v)]:
                for key, val in [
                    ("gross", t["gross_pnl"]),
                    ("fee", t["fee"]),
                    ("net", t["nav"] - t["prior_nav"]),
                    ("turnover", t["buy"] + t["sell"]),
                ]:
                    row[tag + "_" + key] = val / t["prior_nav"]
                row[tag + "_fee_cny"] = t["fee"]
            rows.append(row)
    save(pd.DataFrame(rows), "R1_1/shadow/" + arm + "_" + str(seg) + ".parquet")


if __name__ == "__main__":
    m = parent.Market("300")
    groups = parent.frames(m)
    records = defaultdict(set)
    last = {}
    for i, acts in m.actions.items():
        for j, r, *_ in acts:
            records[r].add(j)
            last[r, j] = max(i, last.get((r, j), -1))
    expire = defaultdict(list)
    for key, i in last.items():
        expire[i].append(key)
    cut = DAYS.get_loc("2025-03-03")
    states = build()
    mode = sys.argv[1]
    with mp.get_context("fork").Pool(10) as pool:
        if mode == "continuous":
            pool.map(
                continuous,
                [("M2_liq", p) for p in ["drift", "cut", "band", "annual"]]
                + [("M2", "band")],
            )
        elif mode == "shadow":
            pool.map(shadow, [(a, s) for a in ARMS for s in [1, 2]], chunksize=1)

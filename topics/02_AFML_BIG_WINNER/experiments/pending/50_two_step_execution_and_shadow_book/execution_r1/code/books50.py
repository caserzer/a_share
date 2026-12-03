"""Replay the small-capital matrix through EP48 custody and EP49 selection/clearing conventions."""

from collections import defaultdict
from dataclasses import replace
from functools import partial
import json
import numpy as np
import pandas as pd
from environment50 import contract as c, OUT, parent
from portfolio49 import cents, holdings, targets, open_clear
from followup_contract import (
    CorridorTransferState,
    evaluate_corridor_close,
    withhold_and_split_tranche,
    release_earmark_at_rotation,
)
from paths47 import PRIVATE


def prices(row, names):
    return {
        j: int(round(row[j] * 100)) for j in names if np.isfinite(row[j]) and row[j] > 0
    }


def load_market():
    m = parent.Market("300")
    limits = pd.read_parquet(PRIVATE / "limits/daily.parquet")
    limits["symbol"] = limits.ts_code.str[-2:] + limits.ts_code.str[:6]
    limits["day"] = pd.to_datetime(limits.trade_date)
    for col, attr in [("up_limit", "up"), ("down_limit", "down")]:
        panel = limits.pivot(index="day", columns="symbol", values=col)
        setattr(m, attr, panel.reindex(index=parent.DAYS, columns=m.symbols).to_numpy())
    m.stars = dict(enumerate(m.star))
    m.symbol_map = dict(enumerate(m.symbols))
    m.records = defaultdict(set)
    for events in m.actions.values():
        for j, r, *_ in events:
            m.records[r].add(j)
    return m


def matrix():
    for cap, primary, phases in [
        (2000000, "C2_sub", 5),
        (5000000, "C5_scaled_nosub", 2),
    ]:
        for clock in ("raw_open", "D_close", "D_nextopen"):
            for phase in range(phases):
                for seg in (1, 2):
                    yield cap, primary, clock, phase, seg, "base"
            for seg in (1, 2, 0):
                yield cap, primary, clock, 0, seg, "tariff"
            for variant in ("base", "band"):
                yield cap, primary, clock, 0, 0, variant
        for clock in (
            "sealed_pclose",
            "sealed_sell_downlim",
            "sealed_both_wide",
            "D_close_no_reuse",
        ):
            for seg in (1, 2):
                yield cap, primary, clock, 0, seg, "base"
        controls = (
            ["C2_nosub", "C5_k12_5_sub", "C5_scaled_sub"]
            if cap == 2000000
            else ["C5_legacy45_nosub", "C5_scaled_sub", "C5_legacy45_sub"]
        )
        for spec in controls:
            for phase in range(5 if spec.startswith("C2") else 2):
                for seg in (1, 2):
                    yield cap, spec, "raw_open", phase, seg, "base"
    for seg in (1, 2):
        yield 5000000, "C5_legacy45_sub", "sealed_pclose", 0, seg, "base"


def directory(task):
    return OUT / "arms" / ("_".join(map(str, task)))


class Book:
    def __init__(self, m, groups, task):
        self.m, self.groups, self.task = m, groups, task
        cap, self.spec, self.clock, self.phase, seg, variant = task
        windows = parent.SEG["300"]
        bounds = (windows[0][0], windows[1][1]) if seg == 0 else windows[seg - 1]
        self.a, self.b = parent.DAYS.get_indexer(pd.to_datetime(bounds))
        self.rs, self.hs = (2, 1) if self.spec.startswith("C2") else (5, 5)
        self.kr, self.kh = (
            (12, 5) if "k12" in self.spec else (15, 10 if self.rs == 2 else 6)
        )
        self.cash = np.array(
            [cap * 0.7 / self.rs] * self.rs + [cap * 0.3 / self.hs] * self.hs
        )
        self.pos = np.zeros((len(self.cash), len(m.symbols)), dtype=int)
        self.pending = np.zeros_like(self.pos)
        self.due = np.zeros_like(self.pos)
        self.claims = np.zeros_like(self.cash)
        self.corridor = CorridorTransferState(
            ridge_earmarked_cents=(0,) * self.rs, h5_earmarked_cents=(0,) * self.hs
        )
        self.band = variant == "band"
        self.rate = 0.00012 if variant == "tariff" else 0.0003
        self.clear = open_clear(self.rate)
        self.records = {}
        self.pay, self.listing = defaultdict(list), defaultdict(list)
        self.log = defaultdict(list)
        self.queued = None
        self.sub_owned = set()
        self.allow = np.ones(len(m.symbols), bool)

    def idle(self):
        return (
            np.array(
                self.corridor.ridge_earmarked_cents + self.corridor.h5_earmarked_cents
            )
            / 100
        )

    def rotations(self, i):
        active = {}
        for off, h, s, k in [(0, 10, self.rs, self.kr), (self.rs, 5, self.hs, self.kh)]:
            p = c.active_sleeve_for_session(
                i,
                self.a,
                self.b,
                hold_sessions=h,
                sleeves=s,
                phase_offset=self.phase % (h // s),
            )
            if p is not None:
                active[p + off] = (h, k)
        return active

    def choose(self, active, g, close, equity):
        selected = {}
        if g is None:
            return selected
        for p, (h, k) in active.items():
            n = len(g.r)
            bound = (
                c.ridge_keep_bound(n, k)
                if h == 10
                else c.h5_keep_bound(
                    n, k, mode="legacy_15pct" if "legacy45" in self.spec else "scaled"
                )
            )
            order, ranks, eligible = (
                (g.alpha, g.q, g.liq)
                if h == 5
                else (g.ridge, g.r, dict.fromkeys(g.r, True))
            )
            held = set(np.flatnonzero(self.pos[p]))
            sub = self.spec.endswith("_sub")
            args = dict(
                held_in_sleeve=held,
                seats_k=k,
                keep_bound=bound,
                eligible_mask=eligible,
                close_price_cents=prices(close, order) if sub else {},
                star_mask=self.m.stars,
                sleeve_close_equity_cents=round(equity[p] * 100),
                trade_date=self.date,
                buy_fee_fn=partial(c.default_buy_fee_cents, commission_rate=self.rate),
            )
            names, rejected = c.select_buffered_with_affordable_sub(
                order, enable_sub=sub, **args
            )
            plain = set(names)
            if rejected:
                assert all(j in args["close_price_cents"] for j in rejected)
                plain = set(
                    c.select_buffered_with_affordable_sub(
                        order, enable_sub=False, **args
                    )[0]
                )
            # Admission ranks include the liquidity gate and the same affordability rule.
            if held:
                no_buffer = set(
                    c.select_buffered_with_affordable_sub(
                        order, enable_sub=sub, **(args | dict(keep_bound=0))
                    )[0]
                )
            else:
                no_buffer = set(names)
            for j in rejected:
                self.log["skipped"].append((self.i, p, j, ranks[j]))
            for j in names:
                substitute = j not in plain
                if substitute and j not in held:
                    self.sub_owned.add((p, j))
                self.log["selections"].append(
                    (
                        self.i,
                        p,
                        j,
                        ranks[j],
                        h,
                        j in held,
                        substitute,
                        j in held and j not in no_buffer,
                        (p, j) in self.sub_owned,
                    )
                )
            selected[p] = (h, k, [(j, ranks[j]) for j in names])
        return selected

    def overnight(self):
        i, m = self.i, self.m

        def act(j, kind, v):
            for p in np.flatnonzero(v):
                self.log["actions"].append((i, p, j, kind, v[p]))

        if i in m.conversions:
            old, new, ratio = m.conversions[i]
            v = self.pos[:, old].copy()
            credit = parent.allocate(int(np.floor(v.sum() * ratio + 1e-8)), v).astype(
                int
            )
            self.pos[:, new] += credit
            self.due[:, new] = np.where(
                v, np.maximum(self.due[:, new], self.due[:, old]), self.due[:, new]
            )
            self.pos[:, old] = 0
            act(old, "conversion_out", -v)
            act(new, "conversion_in", credit)
        for j in np.flatnonzero((self.pos + self.pending).sum(0)):
            if (
                j not in m.sourced
                or (i, j) in m.unresolved
                or (
                    m.factor_jump[i, j]
                    and (i, j) not in m.covered
                    and (i, j) not in m.rights
                )
            ):
                raise ValueError(("unresolved action", self.date, m.symbols[j]))
            if not np.isfinite([m.op[i, j], self.mark[j]]).all():
                raise ValueError(("unpriced custody", i, j))
        for j, r, div, pay, ratio, listing in m.actions.get(i, []):
            v = self.records.get((r, j))
            if v is None or not v.any():
                continue
            if div:
                earned = v * div
                self.claims += earned
                self.pay[pay].append((j, earned))
                act(j, "entitlement", earned)
            if ratio:
                q = parent.allocate(int(np.floor(v.sum() * ratio + 1e-8)), v).astype(
                    int
                )
                self.pending[:, j] += q
                self.listing[listing].append((j, q))
                act(j, "share_entitlement", q)
        for j, q in self.listing.pop(i, []):
            self.pos[:, j] += q
            self.pending[:, j] -= q
            act(j, "listed", q)

    def transfers(self, active, reserved):
        if not self.band:
            return
        for p in active:
            leg, idx = ("ridge", p) if p < self.rs else ("h5", p - self.rs)
            self.corridor, amt = release_earmark_at_rotation(self.corridor, leg, idx)
            self.cash[p] += amt / 100
            if amt:
                self.log["transfers"].append((self.i, p, "released", amt))
        for p, (h, _) in active.items():
            if self.i < self.a + h or self.corridor.direction != (
                "ridge_to_h5" if p < self.rs else "h5_to_ridge"
            ):
                continue
            self.corridor, amt, _ = withhold_and_split_tranche(
                self.corridor, max(0, int(cents(self.cash)[p] - reserved[p]))
            )
            self.cash[p] -= amt / 100
            if amt:
                self.log["transfers"].append((self.i, p, "withheld", amt))

    def seal(self, choices, close):
        i, m = self.i, self.m
        plan, _, _ = targets(
            choices,
            self.pos,
            self.due,
            i,
            self.cash,
            self.claims,
            self.pending,
            close,
            self.allow,
            self.allow,
            self.date,
            self.rate,
        )
        demands = {(p, j): v[p] for j, v in plan.items() for p in np.flatnonzero(v)}
        ids = {j for _, j in demands}
        ref = prices(close, ids)
        sell = ref if self.clock == "sealed_pclose" else prices(m.down[i], ids)
        buy = ref.copy()
        if self.clock == "sealed_both_wide":
            up = prices(m.up[i], ids)
            buy = {
                j: c.daily_close_buy_limit_cents(ref[j], up[j], max_premium_bps=300)
                for j in ids
                if j in up
            }
        # A suspended or converted security can lack statutory limits. An unquotable
        # ticket has no auction submission. Retain its original plan in the order audit.
        valid = {j for j in ids if j in buy and j in sell and buy[j] >= sell[j] > 0}
        for j in ids - valid:
            self.log["omitted"].append((i, j, "no_valid_statutory_limit"))
        frozen = c.freeze_split_limit_orders(
            base_demands={k: v for k, v in demands.items() if k[1] in valid},
            close_holdings=holdings(self.pos),
            settled_cash_cents=cents(self.cash),
            buy_limit_cents=buy,
            sell_limit_cents=sell,
            star_mask=m.stars,
            instrument_code=m.symbol_map,
            signal_date=str(parent.DAYS[i - 1].date()),
            trade_date=self.date,
            commission_rate=self.rate,
        )

        for o in frozen.orders:
            self.log["sealed_tickets"].append(
                (
                    i - 1,
                    i,
                    o.security,
                    o.buy_limit_cents,
                    o.sell_limit_cents,
                    list(o.closing_inventory),
                    list(o.crossed),
                    list(o.external),
                )
            )
        for p, reserved in enumerate(frozen.reserved_cents):
            settled = cents(self.cash)[p]
            self.log["budgets"].append(
                (i - 1, i, p, settled, settled, settled, reserved)
            )
        return frozen

    def order(
        self, j, clock, ref, planned, matched, q, px, fee, limit=None, submitted=None
    ):
        self.log["orders"].append(
            (self.i, j, clock, ref, planned, matched, q, px, fee, limit, submitted)
        )
        self.plan += planned * ref
        self.matched += matched * ref
        self.fees += fee
        if q:
            self.trades += 1
            self.min_count += round(abs(q) * px * self.rate, 2) < 5
            self.cash_flow -= q * px + fee

    def pooled(self, choices, seal):
        i, m, px = self.i, self.m, self.m.op[self.i]
        plan, intent, _ = targets(
            choices,
            self.pos,
            self.due,
            i,
            self.cash,
            self.claims,
            self.pending,
            px,
            m.buy[i],
            m.sell[i],
            self.date,
            self.rate,
        )
        if seal is None:
            self.cash, fills, _ = self.clear(
                intent,
                self.pos,
                self.cash,
                px,
                m.buy[i],
                m.sell[i],
                m.star,
                self.date,
                m.symbols,
            )
            fills = {
                j: (f[0], int(sum(f[1])), sum(f[2]), f[3]) for j, f in fills.items()
            }
        else:
            seal = replace(
                seal,
                orders=tuple(
                    o
                    for o in seal.orders
                    if tuple(self.pos[:, o.security]) == o.closing_inventory
                ),
            )
            ids = [o.security for o in seal.orders]
            actual = c.settle_split_limit_open(
                seal,
                opening_cash_cents=cents(self.cash),
                opening_holdings=holdings(self.pos),
                open_price_cents=prices(px, ids),
                can_buy=dict(enumerate(m.buy[i])),
                can_sell=dict(enumerate(m.sell[i])),
                auction_date=self.date,
            )
            self.cash += (np.array(actual.cash_cents) - cents(self.cash)) / 100
            fills = {}
            for o in seal.orders:
                j = o.security
                flow = np.array([actual.flows[p, j] for p in range(len(self.cash))])
                fee = actual.fees_cents[j]
                fills[j] = (
                    flow,
                    actual.external_shares[j],
                    fee / 100,
                    np.array(c._allocate(fee, list(map(abs, o.external)))) / 100,
                )
        for j in sorted(set(plan) | set(fills)):
            flow, q, fee, pfee = fills.get(j, (None, 0, 0, None))
            v = plan.get(j)
            planned = v.sum() if v is not None else 0
            matched = min(abs(planned), max(0, np.sign(planned) * q))
            self.order(j, "open", px[j], abs(planned), matched, q, px[j], fee)
            if flow is None:
                continue
            assert sum(flow) == q
            self.pos[:, j] += flow.astype(int)
            for p in np.flatnonzero(flow):
                self.log["flows"].append((i, p, j, "open", flow[p], px[j], pfee[p]))
        for p, (h, k, names) in choices.items():
            for j, _ in names:
                if self.pos[p, j] > 0:
                    self.due[p, j] = i + h

    def sell(self, obligations):
        i, m = self.i, self.m
        available = {
            k: min(v, self.pos[k]) for k, v in obligations.items() if self.pos[k]
        }
        ids = {j for _, j in available}
        down = prices(m.down[i], ids)
        # Retain unquotable frozen sales in the denominator, with no fill.
        offers = {k: v for k, v in available.items() if k[1] in down}
        sold = c.settle_step1_expiring_sells(
            opening_cash_cents=cents(self.cash),
            opening_holdings=holdings(self.pos),
            sell_obligations=offers,
            sell_limit_cents=down,
            exec_price_cents=prices(m.op[i], ids),
            can_sell=dict(enumerate(m.sell[i])),
            star_mask=m.stars,
            trade_date=self.date,
            commission_rate=self.rate,
        )
        self.cash += (np.array(sold.confirmed_cash_cents) - cents(self.cash)) / 100
        for (p, j), q in sold.sold_by_sleeve.items():
            self.pos[p, j] -= q
        planned = defaultdict(int)
        for (p, j), q in obligations.items():
            planned[j] += q
        for j, plan in planned.items():
            q = sold.external_sold_shares.get(j, 0)
            ref = m.cl[i - 1, j]
            fee = sold.fees_cents.get(j, 0)
            px = m.op[i, j] if q else 0
            self.order(j, "sell_open", ref, plan, q, -q, px, fee / 100, down.get(j))
            qs = [sold.sold_by_sleeve.get((p, j), 0) for p in range(len(self.cash))]
            for p, f in enumerate(c._allocate(fee, qs)):
                if qs[p]:
                    self.log["flows"].append(
                        (i, p, j, "sell_open", -qs[p], px, f / 100)
                    )

    def freeze_buys(self, choices, opening_cash):
        i, m = self.i, self.m
        delayed = self.clock == "D_nextopen"
        t = i + int(delayed)
        if not choices:
            return None
        px = m.cl[i] if delayed else m.op[i]
        ids = {j for _, _, names in choices.values() for j, _ in names}
        ref, up = prices(px, ids), prices(m.up[t], ids)
        assert ids <= ref.keys()
        equity = self.cash + self.claims + (self.pos + self.pending) @ np.nan_to_num(px)
        limits = {
            j: c.daily_close_buy_limit_cents(
                ref[j], up[j], max_premium_bps=300 if delayed else 500
            )
            for j in ids & up.keys()
        }
        seats = []
        due = {}
        for p, (h, k, names) in choices.items():
            for j, _ in names:
                due[p, j] = i + h
                ideal = round(equity[p] * 100 / k)
                if j not in limits:
                    plan = max(0, ideal / ref[j] - self.pos[p, j])
                    self.order(j, "buy_no_limit", ref[j] / 100, plan, 0, 0, 0, 0)
                    continue
                seats.append(c.Step2SeatTarget(p, j, ideal, 2 * ideal))
        budget = c.close_buy_budget(
            opening_cash,
            cents(self.cash),
            reuse_sale_proceeds=self.clock != "D_close_no_reuse",
        )
        frozen = c.freeze_step2_confirmed_cash_buys(
            confirmed_cash_cents=budget,
            post_sell_holdings=holdings(self.pos),
            seats=seats,
            sizing_ref_price_cents=ref,
            buy_limit_cents=limits,
            star_mask=m.stars,
            instrument_code=m.symbol_map,
            trade_date=str(parent.DAYS[t].date()),
            commission_rate=self.rate,
        )
        available = cents(self.cash)
        for p, reserved in enumerate(frozen.reserved_cents):
            self.log["budgets"].append(
                (i, t, p, opening_cash[p], available[p], budget[p], reserved)
            )
        return frozen, due

    def buy(self, queue):
        if queue is None:
            return
        i, m = self.i, self.m
        frozen, due = queue
        assert frozen.trade_date == self.date
        delayed = self.clock == "D_nextopen"
        px = m.op[i] if delayed else m.cl[i]
        ids = frozen.planned_buy_shares
        allowed = {
            j: bool(m.buy[i, j])
            if delayed
            else bool((m.buy[i, j] or m.sell[i, j]) and px[j] < m.up[i, j] - 1e-6)
            for j in ids
        }
        result = c.settle_step2_buys(
            frozen,
            confirmed_cash_cents=cents(self.cash),
            post_sell_holdings=holdings(self.pos),
            exec_price_cents=prices(px, ids),
            can_buy=allowed,
            star_mask=m.stars,
        )
        self.cash += (np.array(result.ending_cash_cents) - cents(self.cash)) / 100
        for k, q in result.bought_by_sleeve.items():
            self.pos[k] += q
            self.due[k] = due[k]
        orders = {o.security: o for o in frozen.orders}
        for j, plan in ids.items():
            q = result.external_bought_shares.get(j, 0)
            fee = result.fees_cents.get(j, 0)
            o = orders.get(j)
            label = "buy_nextopen" if delayed else "buy_close"
            self.order(
                j,
                label,
                frozen.plan_ref_cents[j] / 100,
                float(plan),
                q,
                q,
                px[j] if q else 0,
                fee / 100,
                o.buy_limit_cents if o else None,
                sum(o.external_by_sleeve) if o else 0,
            )
            qs = [result.bought_by_sleeve.get((p, j), 0) for p in range(len(self.cash))]
            for p, f in enumerate(c._allocate(fee, qs)):
                if qs[p]:
                    self.log["flows"].append((i, p, j, label, qs[p], px[j], f / 100))

    def step(self, i):
        self.i = i
        m = self.m
        self.date = str(parent.DAYS[i].date())
        close = m.cl[i - 1]
        self.mark = m.op[i] if i == self.b else m.cl[i]
        self.plan = self.matched = self.fees = self.trades = self.min_count = (
            self.cash_flow
        ) = 0
        starting = (self.cash + self.idle()).sum()
        act = self.rotations(i)
        choices = self.choose(
            act,
            self.groups.get(i),
            close,
            self.cash + self.claims + (self.pos + self.pending) @ np.nan_to_num(close),
        )
        held = set(np.flatnonzero((self.pos + self.pending).sum(0)))
        selected = {(p, j) for p, (_, _, names) in choices.items() for j, _ in names}
        obligations = {
            (p, j): self.pos[p, j]
            for p, j in zip(*np.where((self.pos > 0) & (self.due <= i)))
            if (p, j) not in selected
        }
        seal = self.seal(choices, close) if self.clock.startswith("sealed") else None
        self.overnight()
        held.update(np.flatnonzero((self.pos + self.pending).sum(0)))
        self.log["coverage"].append(
            (i, self.date, sorted(held), sorted({j for _, j in selected}))
        )
        reserved = (
            seal.reserved_cents
            if seal
            else self.queued[0].reserved_cents
            if self.queued
            else np.zeros(len(self.cash))
        )
        self.transfers(act, reserved)
        if self.clock == "raw_open" or seal is not None:
            self.pooled(choices, seal)
        else:
            opening = cents(self.cash)
            self.buy(self.queued)
            self.queued = None
            self.sell(obligations)
            for p, (h, k, names) in choices.items():
                for j, _ in names:
                    if self.pos[p, j]:
                        self.due[p, j] = i + h
            if self.clock != "D_nextopen":
                self.buy(self.freeze_buys(choices, opening))
        paid = 0.0
        for j, val in self.pay.pop(i, []):
            self.cash += val
            self.claims -= val
            paid += val.sum()
            for p in np.flatnonzero(val):
                self.log["actions"].append((i, p, j, "payment", val[p]))
        if self.clock == "D_nextopen":
            self.queued = self.freeze_buys(choices, cents(self.cash))
        for j in m.records[i]:
            self.records[i, j] = self.pos[:, j].copy()
        ids = np.flatnonzero((self.pos + self.pending).sum(0))
        assert np.isfinite(self.mark[ids]).all()
        values = (self.pos + self.pending)[:, ids] @ self.mark[ids]
        idle = self.idle()
        wealth = self.cash + self.claims + values + idle
        if self.band:
            self.corridor = evaluate_corridor_close(
                self.corridor,
                round(wealth[: self.rs].sum() * 100),
                round(wealth[self.rs :].sum() * 100),
            )
        err = (self.cash + idle).sum() - starting - paid - self.cash_flow
        assert (
            abs(err) < 0.005
            and self.cash.min() >= -1e-7
            and self.pos.min() >= 0
            and self.pending.min() >= 0
        )
        self.log["daily"].append(
            (
                i,
                self.date,
                wealth.sum(),
                (self.cash + idle).sum(),
                self.claims.sum(),
                values.sum(),
                self.fees,
                self.plan,
                self.matched,
                self.trades,
                self.min_count,
                err,
            )
        )
        self.log["sleeves"].extend(
            (i, p, self.cash[p], idle[p], self.claims[p], values[p])
            for p in range(len(self.cash))
        )
        self.log["custody"].extend(
            (i, p, j, self.pos[p, j], self.pending[p, j], self.due[p, j])
            for p, j in zip(*np.nonzero(self.pos + self.pending))
        )
        self.sub_owned = {k for k in self.sub_owned if self.pos[k] > 0}

    def run(self):
        path = directory(self.task)
        path.mkdir(parents=True, exist_ok=True)
        for i in range(self.a, self.b + 1):
            self.step(i)
        assert self.queued is None
        for name, cols in SCHEMA.items():
            pd.DataFrame(self.log.pop(name, []), columns=cols.split()).to_parquet(
                path / (name + ".parquet"), index=False, compression="zstd"
            )
        (path / "complete.json").write_text(
            json.dumps(dict(task=self.task, days=int(self.b - self.a + 1)))
        )


SCHEMA = dict(
    daily="i date nav cash receivable stock_value fee plan matched trades min_triggers cash_error",
    sleeves="i p cash earmark receivable stock_value",
    custody="i p j shares pending due",
    orders="i j clock reference plan filled external price fee limit_cents submitted",
    flows="i p j clock shares price fee",
    selections="i p j rank h incumbent substitute buffer_only substitute_lineage",
    skipped="i p j rank",
    actions="i p j kind value",
    transfers="i p event cents",
    omitted="i j reason",
    sealed_tickets="freeze_i i j buy_limit_cents sell_limit_cents prior_inventory internal submitted",
    budgets="freeze_i i p before_budget_cents confirmed_cents budget_cents reserved_cents",
    coverage="i date held_j selected_j",
)

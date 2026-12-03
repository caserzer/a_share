"""Execute the signed daily-bar clocks through EP50 custody, with explicit terminal open cutoffs."""

import argparse
import json
import multiprocessing as mp
from runtime50f import (
    ROOT,
    OUT,
    CAP,
    Book,
    SCHEMA,
    np,
    pd,
    parent,
    fc,
    env,
    cents,
    holdings,
    prices,
    targets,
    open_clear,
    matrix,
    bookpath,
    oldpath,
    load_market,
    save,
    jsonout,
)
from books50 import evaluate_corridor_close
from paths47 import PRIVATE


class ContinuousBook(Book):
    def __init__(self, m, groups, task):
        clock, mode, phase, tariff = task
        super().__init__(
            m,
            groups,
            (
                CAP,
                "C5_scaled_nosub",
                clock,
                phase,
                0,
                "band" if mode == "band" else "base",
            ),
        )
        self.rate = 0.00012 if tariff == "tariff" else 0.0003
        self.clear = open_clear(self.rate)

    def quoted_pool(self, choices, obligations, signal_inventory):
        i, m = self.i, self.m
        at_open = self.clock == "raw_open"
        px = m.op[i] if at_open else m.cl[i]
        if at_open:
            buy, sell = m.buy[i], m.sell[i]
        else:
            valid = m.active_close[i]
            buy = valid & (px < m.up[i] - 1e-6)
            sell = valid & (px > m.down[i] + 1e-6)
        selected = {(p, j) for p, (_, _, names) in choices.items() for j, _ in names}
        # Newly listed or converted stock remains in sleeve equity. A frozen maturity
        # cannot sell more than its signal-close quantity or fund purchases from that excess.
        pos = self.pos.copy()
        pending = self.pending.copy()
        for p, j in zip(*np.nonzero((pos > 0) & (self.due <= i))):
            if (p, j) not in selected:
                n = min(int(pos[p, j]), obligations.get((p, j), 0))
                pending[p, j] += pos[p, j] - n
                pos[p, j] = n
        plan, intents, _ = targets(
            choices,
            pos,
            self.due,
            i,
            self.cash,
            self.claims,
            pending,
            px,
            buy,
            sell,
            self.date,
            self.rate,
        )
        for j, values in intents.items():
            values[:] = np.maximum(
                values, -np.minimum(self.pos[:, j], signal_inventory[:, j])
            )
        due_by_security = {}
        for (p, j), qty in obligations.items():
            plan[j][p] = -qty
            due_by_security.setdefault(j, np.zeros(len(self.cash), dtype=int))[p] = qty
        self.cash, fills, _ = self.clear(
            intents, self.pos, self.cash, px, buy, sell, m.star, self.date, m.symbols
        )
        clock = "open" if at_open else "close"
        original_notional = matched_notional = 0.0
        for j in sorted(set(plan) | set(fills)):
            intended = plan[j].sum() if j in plan else 0.0
            flow = np.zeros(len(self.cash), dtype=int)
            if j in fills:
                flow, ext, fees, pfee = fills[j]
                q = int(ext.sum())
                fee = sum(fees)
                assert (-flow <= signal_inventory[:, j]).all()
                self.pos[:, j] += flow.astype(int)
                for p in np.flatnonzero(flow):
                    self.log["flows"].append(
                        (i, p, j, clock, int(flow[p]), px[j], pfee[p])
                    )
            else:
                q, fee = 0, 0.0
            ref = m.cl[i - 1, j] if intended < 0 else px[j]
            if not np.isfinite(ref):
                if not q and intended == 0:
                    continue
                raise ValueError(
                    ("unpriced original pooled plan", self.date, j, intended)
                )
            self.order(
                j,
                clock,
                ref,
                abs(intended),
                min(abs(intended), max(0, np.sign(intended) * q)),
                q,
                px[j] if q else 0.0,
                fee,
            )
            # A single external net order can also settle opposing sleeves internally.
            # The registered fill denominator counts the original two sides separately.
            for side, quantities, reference, executed in (
                ("buy", np.maximum(plan[j], 0), px[j], flow),
                ("sell", due_by_security.get(j), m.cl[i - 1, j], -flow),
            ):
                if quantities is None or not quantities.any():
                    continue
                if not np.isfinite(reference) or reference <= 0:
                    raise ValueError(
                        ("unevaluable_missing_plan_reference", self.date, side, j)
                    )
                demand = float(quantities.sum())
                eligible = int(np.maximum(executed[quantities > 0], 0).sum())
                filled = min(demand, eligible)
                original_notional += demand * reference
                matched_notional += filled * reference
                self.log["original_plan"].append(
                    (i, j, side, reference, demand, eligible, filled)
                )
        self.plan, self.matched = original_notional, matched_notional
        for p, (h, _, names) in choices.items():
            for j, _ in names:
                if self.pos[p, j]:
                    self.due[p, j] = i + h

    def two_step(self, choices, obligations):
        i, m = self.i, self.m
        held = holdings(self.pos)
        pend = holdings(self.pending)
        ids = (
            {j for _, j in held}
            | {j for _, j in pend}
            | {j for _, j in obligations}
            | {j for _, _, names in choices.values() for j, _ in names}
        )
        opening = cents(self.cash)
        kwargs = dict(
            session_idx=i,
            mode=self.clock,
            opening_cash_cents=opening,
            claims_cents=cents(self.claims),
            opening_holdings=held,
            pending_holdings=pend,
            due_sessions={key: int(self.due[key]) for key in held},
            rotations=[
                fc.SleeveRotationChoice(p, h, k, tuple(j for j, _ in names))
                for p, (h, k, names) in choices.items()
            ],
            prev_close_cents=prices(m.cl[i - 1], ids),
            open_cents=prices(m.op[i], ids),
            close_cents=prices(m.cl[i], ids) if i < self.b else {},
            up_limit_cents=prices(m.up[i], ids),
            down_limit_cents=prices(m.down[i], ids),
            session_tradable={j: bool(m.active_close[i, j]) for j in ids}
            if i < self.b
            else {},
            star_mask=m.stars,
            instrument_code=m.symbol_map,
            trade_date=self.date,
            signal_sell_obligations=obligations,
            earmarked_cents=np.rint(self.idle() * 100).astype(int),
            commission_rate=self.rate,
        )
        res = fc.settle_daily_close_two_step(**kwargs)
        if i == self.b:
            assert isinstance(res, fc.TerminalOpenSnapshot) and not res.fill_audit_rows
            return
        sold, bought, frozen = res.sell_result, res.buy_result, res.frozen_buys
        budget = sold.confirmed_cash_cents if self.clock == "C_2step_proxy" else opening
        for p, req in enumerate(frozen.reserved_cents):
            assert 0 <= req <= budget[p]
            self.log["budgets"].append(
                (i, i, p, opening[p], sold.confirmed_cash_cents[p], budget[p], req)
            )
        submitted = {
            o.security: (sum(o.external_by_sleeve), o.buy_limit_cents)
            for o in frozen.orders
        }
        for row in res.fill_audit_rows:
            j = row.security
            isbuy = row.clock == "buy"
            q = int(row.filled_shares) * (1 if isbuy else -1)
            price = m.cl[i, j] if q else 0.0
            fee = (bought if isbuy else sold).fees_cents.get(j, 0)
            limit = kwargs["down_limit_cents"].get(j)
            if isbuy:
                limit = (
                    fc.close_step2_sizing_and_limit(
                        mode=self.clock,
                        open_cents=kwargs["open_cents"],
                        close_cents=kwargs["close_cents"],
                        up_limit_cents=kwargs["up_limit_cents"],
                        securities=[j],
                    )[1]
                ).get(j)
            n = submitted.get(j, (0, None))[0] if isbuy else None
            label = "buy_close" if isbuy else "sell_close"
            self.order(
                j,
                label,
                row.reference_cents / 100,
                float(row.planned_shares),
                abs(q),
                q,
                price,
                fee / 100,
                limit,
                n,
            )
            allocation = bought.bought_by_sleeve if isbuy else sold.sold_by_sleeve
            qs = [allocation.get((p, j), 0) for p in range(len(self.cash))]
            fees = env.contract._allocate(fee, qs)
            for p, k in enumerate(qs):
                if k:
                    self.log["flows"].append(
                        (i, p, j, label, k if isbuy else -k, price, fees[p] / 100)
                    )
        self.cash += (np.array(res.ending_cash_cents) - opening) / 100
        self.pos.fill(0)
        for key, q in res.ending_holdings.items():
            self.pos[key] = q
            self.due[key] = res.updated_due_sessions[key]

    def step(self, i):
        if self.clock in ("D_close", "D_nextopen"):
            super().step(i)
            return
        self.i = i
        m = self.m
        self.date = str(parent.DAYS[i].date())
        before = (self.cash + self.idle()).sum()
        self.plan = self.matched = self.fees = self.trades = self.min_count = (
            self.cash_flow
        ) = 0
        self.mark = m.op[i] if i == self.b else m.cl[i]
        prev = m.cl[i - 1]
        act = self.rotations(i)
        choices = self.choose(
            act,
            self.groups.get(i),
            prev,
            self.cash + self.claims + (self.pos + self.pending) @ np.nan_to_num(prev),
        )
        selected = {(p, j) for p, (_, _, names) in choices.items() for j, _ in names}
        obligations = {
            (p, j): int(self.pos[p, j])
            for p, j in zip(*np.where((self.pos > 0) & (self.due <= i)))
            if (p, j) not in selected
        }
        signal_inventory = self.pos.copy() if self.clock.startswith("raw") else None
        self.overnight()
        self.transfers(act, np.zeros(len(self.cash), dtype=int))
        if self.clock.startswith("raw"):
            if i < self.b or self.clock == "raw_open":
                self.quoted_pool(choices, obligations, signal_inventory)
        else:
            self.two_step(choices, obligations)
        paid = 0.0
        if i < self.b:
            for j, v in self.pay.pop(i, []):
                self.cash += v
                self.claims -= v
                paid += v.sum()
                for p in np.flatnonzero(v):
                    self.log["actions"].append((i, p, j, "payment", v[p]))
            for j in m.records[i]:
                self.records[i, j] = self.pos[:, j].copy()
        ph, js = np.nonzero(self.pos + self.pending)
        assert np.isfinite(self.mark[js]).all()
        value = np.bincount(
            ph,
            weights=(self.pos[ph, js] + self.pending[ph, js]) * self.mark[js],
            minlength=len(self.cash),
        )
        idle = self.idle()
        wealth = self.cash + self.claims + value + idle
        if self.band and i < self.b:
            self.corridor = evaluate_corridor_close(
                self.corridor,
                round(wealth[: self.rs].sum() * 100),
                round(wealth[self.rs :].sum() * 100),
            )
        err = (self.cash + idle).sum() - before - paid - self.cash_flow
        assert abs(err) < 0.005 and self.cash.min() >= -1e-7
        self.log["daily"].append(
            (
                i,
                self.date,
                wealth.sum(),
                (self.cash + idle).sum(),
                self.claims.sum(),
                value.sum(),
                self.fees,
                self.plan,
                self.matched,
                self.trades,
                self.min_count,
                err,
            )
        )
        self.log["sleeves"].extend(
            (i, p, self.cash[p], idle[p], self.claims[p], value[p])
            for p in range(len(self.cash))
        )
        self.log["custody"].extend(
            (i, p, j, self.pos[p, j], self.pending[p, j], self.due[p, j])
            for p, j in zip(ph, js)
        )


def job(task):
    clock, mode, phase, tariff = task
    path = bookpath(task)
    path.mkdir(parents=True, exist_ok=True)
    reuse = phase == 0 and tariff == "base" and clock in ("D_close", "D_nextopen")
    source = (
        oldpath(clock, mode, phase, "tariff" if tariff == "tariff" else None)
        if reuse
        else path
    )
    if not reuse:
        x = ContinuousBook(market, groups, task)
        for i in range(x.a, x.b + 1):
            x.step(i)
        assert x.queued is None
        for name in (
            "daily",
            "sleeves",
            "custody",
            "orders",
            "flows",
            "selections",
            "actions",
            "transfers",
            "budgets",
        ):
            save(
                pd.DataFrame(x.log.pop(name, []), columns=SCHEMA[name].split()),
                path / (name + ".parquet"),
            )
        if clock.startswith("raw"):
            columns = "i j side reference plan eligible_filled_shares filled".split()
            save(
                pd.DataFrame(x.log["original_plan"], columns=columns),
                path / "original_plan.parquet",
            )
    d = pd.read_parquet(source / "daily.parquet")
    final = int(d.i.iloc[-1])
    orders = pd.read_parquet(source / "orders.parquet")
    ts = orders.loc[orders.i.eq(final)]
    assert len(d) == 1391 and d.date.iloc[-1] == "2026-10-12"
    assert set(ts.clock) <= set({"open", "sell_open", "buy_nextopen"})
    if clock in ("raw_close", "C_2step_proxy", "C_2step_strict"):
        assert ts.empty
    if reuse:
        actions = pd.read_parquet(source / "actions.parquet")
        assert not len(actions.loc[actions.i.eq(final) & actions.kind.eq("payment")]), (
            "terminal payment timing requires review"
        )
    raw = pd.read_parquet(source / "custody.parquet")
    terminal = raw.loc[raw.i.eq(final)].copy()
    terminal["open_mark_CNY"] = market.op[final, terminal.j.to_numpy(dtype=int)]
    terminal["listed_due"] = np.where(terminal.due <= final, terminal.shares, 0)
    terminal["pending_value_CNY"] = terminal.pending * terminal.open_mark_CNY
    terminal["symbol"] = market.symbols[terminal.j.to_numpy(dtype=int)]
    save(terminal, path / "terminal.parquet")
    meta = dict(
        clock=clock,
        mode=mode,
        phase=phase,
        tariff=tariff,
        days=len(d),
        reused=bool(reuse),
    )
    if reuse:
        meta["sealed_source"] = str(source.relative_to(ROOT))
    jsonout(meta, path / "source.json")
    print(task, "reuse" if reuse else "run", round(d.nav.iloc[-1], 2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--pooled-only", action="store_true")
    args = parser.parse_args()
    proof = json.loads((OUT / "F0/verification.log").read_text().split("\n", 1)[1])
    assert (
        proof["20m_band_max_error_CNY"] < 1e-6
        and proof["5m_band_custody_max_error_CNY"] < 0.005
    )
    market = load_market()
    raw = (
        pd.read_parquet(PRIVATE / "close.parquet")
        .reindex(index=parent.DAYS, columns=market.symbols)
        .to_numpy()
    )
    market.active_close = (market.buy | market.sell) & np.isfinite(raw) & (raw > 0)
    groups = parent.frames(market)
    tasks = [
        t
        for t in matrix()
        if (not args.pooled_only or t[0].startswith("raw"))
        and not (args.resume and (bookpath(t) / "source.json").exists())
    ]
    with mp.get_context("fork").Pool(args.workers, maxtasksperchild=3) as pool:
        pool.map(job, tasks, chunksize=1)

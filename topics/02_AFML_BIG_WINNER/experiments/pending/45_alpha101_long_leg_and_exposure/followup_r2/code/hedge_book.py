"""Self-financed C1/IF historical ledger. Cash and transaction amounts are yuan."""

from env45 import *
from collections import defaultdict
import math

INITIAL = 10_000_000.0
MULT = 300.0
TICK = 0.2


class Equity:
    def __init__(self, m, grid, fees):
        self.m = m
        self.ids, self.den = grid
        self.bf, self.sf = fees
        self.cash = np.full(5, INITIAL * 0.8 / 5)
        self.lots = [{} for _ in range(5)]
        self.journal = []

    def move(self, amount):
        """Positive goes from settled stock cash to futures; negative is paid back equally."""
        if amount > 0:
            amount = min(amount, self.cash.sum())
            if amount > 0:
                self.cash -= amount * self.cash / self.cash.sum()
        else:
            self.cash -= amount / 5
        return amount

    def step(self, i, start, end, retain):
        op, cl, buy, sell, actions = self.m.planes
        price = op[i]
        marks = price if i == end else cl[i]
        flows = [defaultdict(float) for _ in range(5)]
        for p, book in enumerate(self.lots):
            locked = 0.0
            proceeds = 0.0
            for sym, (units, due) in list(book.items()):
                amount = units * price[sym]
                if due <= i and sell[i, sym]:
                    proceeds += amount
                    j = sym
                    for old, new, date in actions:
                        if sym == old and i >= date:
                            j = new
                    flows[p][j] -= amount
                    del book[sym]
                else:
                    locked += amount
            if (i - start) % 5 != p or i + 5 > end or self.den[i] == 0:
                continue
            picks = [j for j in self.ids[i] if j >= 0 and buy[i, j] and j not in book]
            frac = len(picks) / self.den[i]
            avail = self.cash[p] + proceeds * (1 - self.sf)
            # Divert today's newly realized proceeds only after settlement (next session).
            avail = max(0.0, avail - max(0.0, retain))
            budget = min(
                (avail + locked) / (1 + self.bf * frac),
                avail / (max(frac, 1e-12) * (1 + self.bf)),
            )
            per = budget / self.den[i]
            for j in picks:
                if per > 0:
                    book[j] = (per / price[j], i + 5)
                    flows[p][j] += per
        gross = defaultdict(lambda: [0.0, 0.0])
        for sleeve in flows:
            for sym, f in sleeve.items():
                gross[sym][int(f < 0)] += abs(f)
        fee = turn = 0.0
        for p, sleeve in enumerate(flows):
            for sym, f in sleeve.items():
                positive, negative = gross[sym]
                cross = min(positive, negative)
                base = positive if f > 0 else negative
                ext = f * (1 - cross / base) if base else 0.0
                cost = ext * self.bf if ext > 0 else -ext * self.sf
                self.cash[p] -= f + cost
                fee += cost
                turn += abs(ext)
                self.journal.append(
                    (self.m.days[i], p, self.m.symbols[sym], f, ext, cost)
                )
        equity = sum(
            units * marks[j] for sleeve in self.lots for j, (units, _) in sleeve.items()
        )
        assert np.isfinite(equity) and self.cash.min() > -0.00001
        return equity + self.cash.sum(), equity, fee, turn


def run(m, grid, prices, choices, beta, span, fee, mode):
    scope, first, last = span
    a, b = m.days.get_indexer(pd.to_datetime([first, last]))
    eq = Equity(m, grid, FEE[fee])
    prior_stock = 0.8 * INITIAL
    F = 0.2 * INITIAL
    held = None
    qty = 0
    prevmark = 0.0
    prevreq = 0.0
    mirror_cash = F
    rows = []
    orders = []
    netpnl = 0.0
    is_dynamic = mode == "dynamic"
    records = prices
    for i in range(a, b + 1):
        t = m.days[i]
        closing = i == b
        new = choices[t][0]
        lagprice = choices[t][1]
        r = records[t, new]
        oldrow = records[t, held] if held else None
        ratio = F / (F + prior_stock)
        need = (
            0.2 * (F + prior_stock) - F
            if is_dynamic and (ratio < 0.12 or ratio > 0.28)
            else 0.0
        )
        if is_dynamic and F < prevreq:
            need = max(need, prevreq - F)
        if need < 0:
            need = max(need, -max(0.0, min(1e7, 0.9 * (F - prevreq) - 10)))
        paid = eq.move(need)
        F += paid
        mirror_cash += paid
        # Position value at the opening, including P&L from yesterday's settlement.
        overnight = qty * MULT * (prevmark - oldrow.open) if qty else 0.0
        F += overnight
        desired = (
            0
            if closing or mode == "unhedged"
            else int(prior_stock * max(0.0, beta.at[m.days[i - 1]]) / (lagprice * MULT))
        )
        dayfees = slip = 0.0
        rotation = False
        calls = 0

        def transaction(contract, change, row):
            # Positive change adds a short. Every previously held contract was opened on a prior day.
            nonlocal F, dayfees, slip
            if not change:
                return True
            lower, upper = row.down_limit, row.up_limit
            if pd.isna(lower) or pd.isna(upper):
                # Ordinary IF contracts >5 sessions from delivery. Use only fills safely inside
                # the exchange band regardless of which way its published tick rounding goes.
                assert abs(row.open / row.pre_settle - 1) < 0.095
                lower = row.pre_settle * 0.90 + TICK
                upper = row.pre_settle * 1.10 - TICK
            fill = row.open - (TICK if change > 0 else -TICK)
            if (
                row.vol <= 0
                or (change > 0 and fill < lower)
                or (change < 0 and fill > upper)
            ):
                return False
            if not np.isfinite(row.trading_fee_rate) or row.trading_fee_rate <= 0:
                raise ValueError("missing fee")
            cost = abs(change) * MULT * fill * row.trading_fee_rate / 10000
            drag = abs(change) * MULT * TICK
            dayfees += cost
            slip += drag
            F -= cost + drag
            orders.append(
                (
                    t,
                    contract,
                    "open_short" if change > 0 else "close_prior",
                    abs(change),
                    row.open,
                    fill,
                    cost,
                    drag,
                    rotation,
                )
            )
            return True

        if held and held != new:
            rotation = True
            if transaction(held, -qty, oldrow):
                qty = 0
                held = None
        if not held or held == new:
            margin = max(0.15, r.short_margin_rate / 100)
            # Determine exact affordable integer target including incremental trading costs.
            affordable = min(desired, max(0, int(F / (MULT * r.open * margin))))
            while (
                affordable > 0
                and affordable * MULT * r.open * margin
                + abs(affordable - qty)
                * MULT
                * (TICK + (r.open + TICK) * r.trading_fee_rate / 10000)
                > F
            ):
                affordable -= 1
            calls = int(qty * MULT * r.open * margin > F)
            if transaction(new, affordable - qty, r):
                qty = affordable
                held = new if qty else None
        h = records[t, held] if qty else None
        mark = h.open if qty and closing else h.settle if qty else 0.0
        intraday = qty * MULT * (h.open - mark) if qty else 0.0
        F += intraday
        prevmark = mark
        stock, invested, stockfee, turn = eq.step(i, a, b, max(0.0, need - paid))
        equity = stock + F
        mirror = stock + mirror_cash
        netpnl += overnight + intraday - dayfees - slip
        assert abs(equity - mirror - netpnl) < 1e-5
        prevreq = (
            qty * MULT * mark * max(0.15, h.short_margin_rate / 100) if qty else 0.0
        )
        rows.append(
            dict(
                date=t,
                nav=equity / INITIAL,
                stock=stock,
                invested=invested,
                stock_cash=eq.cash.sum(),
                future=F,
                margin=prevreq,
                margin_gap=max(0, prevreq - F),
                transfer=paid,
                residual_request=need - paid,
                contract=held,
                qty=qty,
                target=desired,
                fees=dayfees,
                slip=slip,
                stock_fee=stockfee,
                stock_turnover=turn,
                overnight_pnl=overnight,
                intraday_pnl=intraday,
                mirror_nav=mirror / INITIAL,
                forced_reduce=calls,
                beta=beta.at[m.days[i - 1]],
                future_ratio=F / equity,
            )
        )
        prior_stock = stock
        if F < 0 or (closing and qty):
            break
    return (
        pd.DataFrame(rows).set_index("date"),
        pd.DataFrame(
            orders,
            columns="date contract side lots open fill fee slippage roll".split(),
        ),
        pd.DataFrame(
            eq.journal, columns="date sleeve instrument flow external fee".split()
        ),
    )


def main():
    m = market(False)
    f = pd.read_parquet(
        OUT / "scores.parquet", columns=["signal_date", "entry_idx", "instrument", "C1"]
    )
    grid = target_grid(m, f, "C1", "Top10")
    b = pd.read_parquet(RES / "hedge_beta.parquet")
    pc = pd.read_parquet(RES / "IF_market.parquet")
    records = {(r.date, r.ts_code): r for r in pc.itertuples()}
    sel = pd.read_csv(RES / "IF_choices.csv", parse_dates=["date"])
    choices = {r.date: (r.contract, r.previous_price) for r in sel.itertuples()}
    summary = []
    for fee in ("paper", "project", "zero"):
        beta = b[b.fee == fee].beta
        for scope, st, en in windows(m):
            for mode in ("dynamic", "isolated", "unhedged"):
                d, orders, stock_orders = run(
                    m, grid, records, choices, beta, (scope, st, en), fee, mode
                )
                if mode == "unhedged":
                    orig = pd.read_parquet(OUT / "books/C1" / fee / f"{scope}.parquet")
                    np.testing.assert_allclose(d.nav, 0.8 * orig.nav + 0.2, atol=1e-12)
                dest = RES / "hedge" / fee / mode
                dest.mkdir(parents=True, exist_ok=True)
                d.to_parquet(dest / f"{scope}.parquet")
                orders.to_parquet(dest / f"{scope}_orders.parquet")
                stock_orders.to_parquet(dest / f"{scope}_stocks.parquet", index=False)
                daily = d.nav.pct_change().iloc[1:-1]
                x = full_index().pct_change().reindex(daily.index)
                summary.append(
                    dict(
                        mode=mode,
                        fee=fee,
                        scope=scope,
                        start=st,
                        scheduled=en,
                        end=d.index[-1],
                        net=d.nav.iloc[-1] - 1,
                        dd=(d.nav / d.nav.cummax().clip(lower=1) - 1).min(),
                        beta=daily.cov(x) / x.var(),
                        mirror_net=d.mirror_nav.iloc[-1] - 1,
                        max_gap=d.margin_gap.max(),
                        transfers=d.transfer.ne(0).sum(),
                        inflow=d.transfer.clip(lower=0).sum(),
                        outflow=-d.transfer.clip(upper=0).sum(),
                        forced=d.forced_reduce.sum(),
                        underhedged=(d.qty < d.target).sum(),
                        fees=d.fees.sum(),
                        slippage=d.slip.sum(),
                        stock_fees=d.stock_fee.sum(),
                        max_margin=d.margin.max(),
                        ending_qty=d.qty.iloc[-1],
                        solvent=d.future.min() >= 0,
                    )
                )
    pd.DataFrame(summary).to_csv(RES / "hedge_accounts.csv", index=False)


if __name__ == "__main__":
    main()

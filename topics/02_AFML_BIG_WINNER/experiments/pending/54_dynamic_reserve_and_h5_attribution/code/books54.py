"""Registered R5 and R10 cash book adapters. Importing them does not run a replay."""

from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from math import floor, sqrt
from pathlib import Path
import sys

from contract54 import ep53, reserve_day

TEN_CASH = {"TEN_DRIFT", "TEN_CORRIDOR", "TEN_CAP"}


def account_rules(config, arm):
    definitions = {**config["controls"], **config["primary"], **config["conditional"]}
    spec = definitions[arm]
    base = account_rules(config, spec["control"]) if "control" in spec else config["rules"]["defaults"]
    return base | spec["changes"]


def cents(cny):
    return int((Decimal(str(cny)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class PrimaryBook:
    """Native stock journals stay on stock.log. log holds whole NAV and reserve journals."""

    def __init__(self, stock, config, arm, phase, target_for_session, track="historical"):
        if arm not in set(config["primary"]) | {"P_LEG", "P_SLEEVE"} | TEN_CASH:
            raise ValueError(f"{arm} requires its own registered funding or asset settlement")
        spec = account_rules(config, arm)
        self.policies = {leg: spec[leg] for leg in ep53.LEGS}
        history = config["history"]
        self.r10 = spec["schedule"] == "R10"
        rs = 10 if self.r10 else 5
        if phase not in history["phases"] or stock.rs != rs or len(stock.cash) != rs + 5:
            raise ValueError("Stock book does not match the registered schedule and phase")
        self.stock = stock
        ridge_seats = history["ridge_r10"][f"seats_p{phase}"] if self.r10 else history["ridge_r5"]["seats"]
        self.seats = {"ridge": ridge_seats, "h5": history["h5"]["seats"]}
        self.state = ep53.ParkingState(f"{track}/{arm}/p{phase}")
        self.prior_equity = {"ridge": [cents(x) for x in stock.cash[:rs]], "h5": [cents(x) for x in stock.cash[rs:]]}
        self.nav = history["capital_cny"]
        self.target = target_for_session
        self.log = defaultdict(list)
        self.next_session = stock.a
        self.failed = False

    def step(self, i):
        stock = self.stock
        if self.failed or i != self.next_session or i > stock.b:
            raise ValueError("Expected next valuation of an intact account")
        self.failed = True  # A partially settled native stock book must be rebuilt before a retry.
        if i < stock.b:
            e = self.target(i)
            if not 0 <= e <= 1:
                raise ValueError("Equity fraction outside [0, 1]")
            request = cents((1 - e) * self.nav - self.state.unassigned / 100)
            slots = {("ridge" if p < stock.rs else "h5"): p for p in stock.rotations(i)}
            active = {leg: p if leg == "ridge" else p - stock.rs for leg, p in slots.items()}
            opening = {leg: max(0, floor(stock.cash[p] * 100 + 1e-7)) for leg, p in slots.items()}
            day = reserve_day(self.state, i, request, active, opening, self.seats, self.policies,
                              prior_equity=self.prior_equity)
            for leg, p in slots.items():
                stock.cash[p] += (day.available[leg] - opening[leg]) / 100
            self.state = day.state
            self.log["parking_requests"].append((i, day.request_id, e, request))
            self.log["parking_assignments"].extend(day.assigned)
            self.log["parking_payments"].extend(day.paid)
            self.log["parking_deposits"].extend((i, day.request_id, leg, active[leg], n)
                                                for leg, n in day.deposited.items())

        if self.r10:
            stock.step(i, parking=self.state)
        else:
            stock.step(i)
        locks = Counter()
        for claim in self.state.unpaid:
            locks[claim.leg, claim.sleeve] += claim.cents
        for (leg, sleeve), n in locks.items():
            self.log["parking_locks"].append((i, leg, sleeve, n))
        locked = sum(locks.values())
        self.log["parking_balances"].append((i, *self.state.outstanding, locked))
        row = list(stock.log["daily"][-1])
        reserve_cash = (self.state.unassigned + locked) / 100
        row[2] += reserve_cash
        row[3] += reserve_cash
        self.log["daily"].append(tuple(row))
        self.nav = row[2]
        for session, p, cash, earmark, receivable, value in stock.log["sleeves"][-len(stock.cash):]:
            if session != i:
                raise ValueError("Missing a sleeve close")
            leg, local = ("ridge", p) if p < stock.rs else ("h5", p - stock.rs)
            self.prior_equity[leg][local] = cents(cash + earmark + receivable + value) + locks[leg, local]
        if i == stock.b:
            self.log["parking_censored"].extend(self.state.pending_at(i))
        self.next_session += 1
        self.failed = False


def stock_for_arm(ctx, config, arm, phase):
    """Every registered R10 arm uses the same external corridor and native stock settlement."""
    spec = account_rules(config, arm)
    if spec["schedule"] == "R10":
        from ten54 import TenSleeveStock
        return TenSleeveStock(ctx, config, phase, corridor=spec["stock_corridor"], donor_screen=spec["donor"] == "above_mean")
    pending = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(pending / "52_spot_drawdown_controls/code"))
    import runtime52 as rt
    return rt.engine.Book(ctx, config["history"]["clock"], phase, 30, "drift", None)


def historical_book(ctx, config, arm, phase):
    """R5 primary/controls and R10 cash baselines with the original prior-close target."""
    stock = stock_for_arm(ctx, config, arm, phase)
    import runtime52 as rt
    from controls52 import vol_budget
    from statistics51 import benchmark

    vol = benchmark().pct_change(fill_method=None).rolling(20).std(ddof=1) * sqrt(252)
    days = rt.engine.parent.DAYS
    return PrimaryBook(stock, config, arm, phase, lambda i: vol_budget(vol.loc[days[i - 1]], 0.13))

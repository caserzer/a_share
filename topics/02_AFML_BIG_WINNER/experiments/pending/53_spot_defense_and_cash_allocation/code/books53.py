"""EP53 account adapters. Importing these operators does not start a replay."""

from collections import Counter
from math import floor
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from contract53 import ParkingState, initial_sleeves, parking_open, weighted_corridor_tranche

EP52 = Path(__file__).resolve().parents[2] / "52_spot_drawdown_controls"
sys.path.insert(0, str(EP52 / "code"))
import runtime52 as rt
from funds52 import cents as request_in_cents
from followup_contract import release_earmark_at_rotation
from portfolio49 import cents as sleeve_cents


class StaticStockBook(rt.engine.Book):
    """The stock-only component shared by static accounts of identical size, schedule and phase."""

    def __init__(self, ctx, config, arm, phase):
        spec = config["static_arms"][arm]
        stock = config["stock"]
        schedule = stock["schedule"][spec["schedule"]]
        self.ridge_seats = tuple(schedule["ridge_seats_by_phase"][phase])
        ridge, h5, _ = initial_sleeves(config, arm, phase)
        self.h5_weights = (1,) * len(h5)
        corridor = stock["corridor"]
        target = corridor["h5_target_pct"]
        width = target - corridor["inclusive_bounds_pct"][0]
        super().__init__(ctx, config["history"]["clock"], phase, target, "fixed", width, rs=len(ridge))
        self.cash = np.array(ridge + h5, dtype=float) / 100
        self.initial = self.cash.copy()

    def rotations(self, i):
        active = super().rotations(i)
        for p, (hold, _) in active.items():
            if p < self.rs:
                active[p] = (hold, self.ridge_seats[p])
        return active

    def transfers(self, active, reserved):
        # EP51 evaluates the close once, after the parent has emitted the sleeve marks.
        self.band = False
        for p in active:
            leg, local = ("ridge", p) if p < self.rs else ("h5", p - self.rs)
            self.corridor, amount = release_earmark_at_rotation(self.corridor, leg, local)
            if amount:
                self.cash[p] += amount / 100
                self.log["transfers"].append((self.i, p, "released", amount))
        for p, (hold, _) in active.items():
            direction = "ridge_to_h5" if p < self.rs else "h5_to_ridge"
            if self.i < self.a + hold or self.corridor.direction != direction:
                continue
            free = max(0, int(sleeve_cents(self.cash)[p] - reserved[p]))
            self.corridor, amount, tranche = weighted_corridor_tranche(
                self.corridor, free, self.ridge_seats, self.h5_weights
            )
            if amount:
                self.cash[p] -= amount / 100
                self.log["transfers"].append((self.i, p, "withheld", amount))
                self.log["corridor_tranches"].append((self.i, p, direction, amount, tranche))


class CashReturnBook(rt.engine.Book):
    """P00 stock settlement with EP53 ownership and a request-linked reserve journal."""

    def __init__(self, ctx, config, arm, phase, benchmark_vol):
        super().__init__(ctx, config["history"]["clock"], phase, 30, "drift", None)
        self.rule = config["parking"]["arms"][arm]
        self.vol = benchmark_vol  # Prior-close annualized volatility, indexed by exchange session date.
        self.target_vol = config["parking"]["index_vol"]["target"]
        self.principal = {"ridge": tuple(sleeve_cents(self.initial[:self.rs])),
                          "h5": tuple(sleeve_cents(self.initial[self.rs:]))}
        self.parking = ParkingState(f"historical/{arm}/p{phase}")
        self.previous_total = config["history"]["capital_cny"]
        self.failed_session = None
        self.last_valuation = self.a - 1

    def step(self, i):
        if self.failed_session is not None:
            raise RuntimeError(f"Discard the incomplete stock replay at session {self.failed_session}")
        if not self.last_valuation < i <= self.b:
            raise ValueError("Expected a new valuation through the registered terminal open")
        day = None
        if i < self.b:
            sigma = self.vol.loc[rt.engine.parent.DAYS[i - 1]]
            equity_fraction = min(1., self.target_vol / sigma) if pd.notna(sigma) and sigma > 0 else 1.
            request = request_in_cents((1 - equity_fraction) * self.previous_total - self.parking.unassigned / 100)
            active = {}
            for p in self.rotations(i):
                leg, local = ("ridge", p) if p < self.rs else ("h5", p - self.rs)
                active[leg] = local
            slots = {leg: local if leg == "ridge" else self.rs + local for leg, local in active.items()}
            opening = {leg: max(0, floor(self.cash[p] * 100 + 1e-7)) for leg, p in slots.items()}
            day = parking_open(self.parking, i, request, active, opening, self.principal, self.rule)
            for leg, p in slots.items():
                self.cash[p] += (day.available[leg] - opening[leg]) / 100
        try:
            super().step(i)
        except Exception:
            # Native settlement can already have changed custody. Only a fresh replay can retry this day.
            self.failed_session = i
            raise
        if day is not None:
            self.parking = day.state
            self.log["parking_requests"].append((i, day.request_id, equity_fraction, request))
            self.log["parking_assignments"].extend(day.assigned)
            self.log["parking_payments"].extend(day.paid)
            for leg, amount in day.deposited.items():
                self.log["parking_deposits"].append((i, day.request_id, leg, active[leg], amount))
        stock = self.log["daily"][-1]
        self.log["stock_daily"].append(stock)
        owner_locks = Counter()
        for claim in self.parking.unpaid:
            owner_locks[claim.leg, claim.sleeve] += claim.cents
        for (leg, sleeve), amount in owner_locks.items():
            self.log["parking_locks"].append((i, leg, sleeve, amount))
        locked = sum(owner_locks.values())
        outside = (self.parking.unassigned + locked) / 100
        row = list(stock)
        row[2] += outside  # Whole NAV and whole cash include reserve and uncollected claims once.
        row[3] += outside
        self.previous_total = row[2]
        self.last_valuation = i
        self.log["daily"][-1] = tuple(row)
        self.log["parking_balances"].append((i, *self.parking.outstanding, locked))
        if i == self.b:
            self.log["parking_censored"].extend(self.parking.pending_at(i))

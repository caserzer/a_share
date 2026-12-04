"""R10 stock-side settlement with the EP54 outer reserve and seat-weighted tranches."""

from pathlib import Path
import sys

import numpy as np

from contract54 import _whole_cents, ep53

PENDING = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PENDING / "53_spot_defense_and_cash_allocation/code"))
from books53 import StaticStockBook, rt
from followup_contract import release_earmark_at_rotation
from portfolio49 import cents as settled_cents

band = rt.engine.band


def corridor_nav(sleeve_rows, parking):
    """Rows are native CNY sleeve marks, including their native earmarks exactly once."""
    if len(sleeve_rows) != 15 or [row[1] for row in sleeve_rows] != list(range(15)):
        raise ValueError("R10 close requires ten Ridge and five H5 sleeve marks in order")
    values = np.asarray([r[2:] for r in sleeve_rows])
    ridge, h5 = band.corridor_leg_cents(values[:, 0], values[:, 2], values[:, 3], values[:, 1], 10)
    owned = dict(ridge=ridge, h5=h5)
    for claim in parking.unpaid:
        owned[claim.leg] += claim.cents
    return owned["ridge"], owned["h5"]


class TenSleeveStock(StaticStockBook):
    """The native engine settles stocks under drift. This adapter alone issues corridor orders."""

    def __init__(self, ctx, config, phase, *, corridor, donor_screen=False):
        h = config["history"]
        if phase not in h["phases"]:
            raise ValueError("Invalid R10 phase")
        self.ridge_seats = tuple(h["ridge_r10"][f"seats_p{phase}"])
        self.h5_weights = (1,) * 5
        rt.engine.Book.__init__(self, ctx, h["clock"], phase, 30, "drift", None, rs=10)
        amounts = h["initial_leg_cny"]
        ridge = ep53.allocate_cents(100 * amounts["ridge"], self.ridge_seats)
        h5 = ep53.allocate_cents(100 * amounts["h5"], self.h5_weights)
        self.cash = np.array(ridge + h5, dtype=float) / 100
        self.initial = self.cash.copy()
        self.outer_corridor = corridor
        self.donor_screen = donor_screen

    def transfers(self, active, reserved):
        self.band = False
        for slot in active:
            leg, local = ("ridge", slot) if slot < 10 else ("h5", slot - 10)
            self.corridor, n = release_earmark_at_rotation(self.corridor, leg, local)
            if n:
                self.cash[slot] += n / 100
                self.log["transfers"].append((self.i, slot, "released", n))
        for slot, (hold, _) in active.items():
            direction = "ridge_to_h5" if slot < 10 else "h5_to_ridge"
            if self.i < self.a + hold or self.corridor.direction != direction:
                continue
            free = max(0, int(settled_cents(self.cash)[slot] - reserved[slot]))
            if self.donor_screen:
                free = min(free, self.remaining_donor_room[slot])
            self.corridor, n, tranche = ep53.weighted_corridor_tranche(
                self.corridor, free, self.ridge_seats, self.h5_weights)
            if n:
                self.cash[slot] -= n / 100
                self.log["transfers"].append((self.i, slot, "withheld", n))
                self.log["corridor_tranches"].append((self.i, slot, direction, n, tranche))

    def step(self, i, *, parking, remaining_donor_room=None):
        if self.policy != "drift":
            raise ValueError("Inner R10 corridor evaluation must stay disabled")
        if self.donor_screen and i < self.b and (remaining_donor_room is None or
                len(remaining_donor_room) != 15 or not _whole_cents(remaining_donor_room)):
            raise ValueError("Expected per-sleeve donor room after actual reserve outflows")
        self.remaining_donor_room = remaining_donor_room
        opening = self.corridor
        super().step(i)
        raw = self.log["corridor"][-1]
        _, _, _, _, _, _, _, _, withheld, net_to_ridge = raw
        r, h = corridor_nav(self.log["sleeves"][-15:], parking)
        ordinary = i < self.b and self.outer_corridor
        outside = ordinary and (100 * h <= 25 * (r + h) or 100 * h >= 35 * (r + h))
        if ordinary and r + h > 0:
            self.corridor = band.close_instruction(self.corridor, r, h, 30, 5)
        issued = band.new_instruction_day(opening, self.corridor, withheld, ordinary_close=ordinary and r + h > 0)
        self.log["corridor"][-1] = (i, r, h, 5 if ordinary else None, bool(outside and r + h > 0),
                                     issued, self.corridor.direction, self.corridor.remaining_cents,
                                     withheld, net_to_ridge)

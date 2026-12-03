"""EP51 replay using the signed EP50 custody and settlement functions."""

from pathlib import Path
from dataclasses import asdict
from contextlib import contextmanager
import sys
import json
import hashlib
import os
import numpy as np
import pandas as pd

RUN = Path(__file__).resolve().parents[1]
ROOT = RUN.parent
OUT = RUN / "results"
EP50 = next(ROOT.parent.glob("50_*"))
sys.path.insert(0, str(EP50 / "followup_r1/code"))
import accounts50f as native
from runtime50f import fc, parent, SCHEMA, load_market, CAP, read_book
from paths47 import PRIVATE

sys.path.insert(0, str(ROOT / "code"))
import band51 as band
from followup_contract import CorridorTransferState
from accounting51 import full_absolute_mdd, path_drawdown

EXTRA = {
    "corridor": "i ridge_cents h5_cents width outside trigger direction remaining_cents withheld_cents net_to_ridge",
    "caps": "i scale_pct limit_cents native_stock_cents selected_stock_cents eligible_buy_principal_cents selected_buy_principal_cents passive_excess_cents unused_cents",
    "raw_sold": "i j preview final",
    "original_plan": "i j side reference plan eligible_filled_shares filled",
}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def context():
    m = load_market()
    raw = (
        pd.read_parquet(PRIVATE / "close.parquet")
        .reindex(index=parent.DAYS, columns=m.symbols)
        .to_numpy()
    )
    m.active_close = (m.buy | m.sell) & np.isfinite(raw) & (raw > 0)
    sealed = pd.read_parquet(EP50 / "followup_r1/results/daily_accounts.parquet")
    ref = (
        sealed[sealed.book.eq("C_2step_proxy_drift_0_base")]
        .set_index("date")
        .sort_index()
    )
    ref.index = pd.to_datetime(ref.index)
    weekly = band.weekly_reference(ref.iloc[:-1])
    multiplier = weekly.multiplier.reindex(ref.index, method="ffill")
    lag = (
        sealed[sealed.book.eq("M2_liq_5000000_drift")]
        .sort_values("i")
        .set_index("i")[["stock_value", "nav"]]
        .shift()
    )
    lag.iloc[0] = [0, CAP]
    return (
        m,
        parent.frames(m),
        dict(zip(ref.i, multiplier)),
        (lag * 100).round().astype("int64").to_dict("index"),
        weekly,
    )


@contextmanager
def override(obj, name, value):
    original = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, original)


class Book(native.ContinuousBook):
    def __init__(
        self,
        ctx,
        clock,
        phase,
        target,
        policy,
        width,
        rs=5,
        seats="15",
        reserve=0,
        capped=False,
    ):
        m, groups, self.mult, self.lag, _ = ctx
        super().__init__(m, groups, (clock, "drift", phase, "base"))
        self.target, self.policy, self.width = target, policy, width
        self.seats, self.reserve, self.capped = seats, reserve, capped
        self.rs, self.hs = rs, 5

        def split(amount, n):
            q, r = divmod(amount, n)
            return [(q + (i < r)) / 100 for i in range(n)]

        h5 = int(CAP * target)
        self.cash = np.array(
            split(CAP * 100 - reserve * 100 - h5, rs) + split(h5, self.hs)
        )
        self.initial = self.cash.copy()
        self.claims = np.zeros_like(self.cash)
        self.pos = np.zeros((rs + self.hs, len(m.symbols)), int)
        self.pending, self.due = np.zeros_like(self.pos), np.zeros_like(self.pos)
        self.corridor = CorridorTransferState(
            ridge_earmarked_cents=(0,) * rs, h5_earmarked_cents=(0,) * self.hs
        )

    def rotations(self, i):
        active = super().rotations(i)
        if not self.target:
            active = {p: v for p, v in active.items() if p < self.rs}
        if self.seats == "pool_div_10":
            count = len(self.groups[i].r) // 10 if i in self.groups else 0
            active = {p: (h, count) for p, (h, k) in active.items() if count}
        return active

    def transfers(self, active, reserved):
        self.band = self.policy != "drift"
        super().transfers(active, reserved)
        self.band = (
            False  # EP51 evaluates the close after obtaining the ordered sleeve marks.
        )

    def limit(self, nav):
        lag = self.lag[self.i]
        return band.stock_limit_cents(lag["stock_value"], lag["nav"], round(nav * 100))

    def cap_log(self, d):
        self.log["caps"].append(
            (self.i, *asdict(d).values(), d.passive_excess_cents, d.unused_cents)
        )

    def quoted_pool(self, choices, obligations, signal_inventory):
        if not self.capped:
            return super().quoted_pool(choices, obligations, signal_inventory)
        clear = self.clear

        def capped(intents, pos, cash, px, buy, sell, star, date, symbols):
            qty = (pos + self.pending).sum(axis=0)
            used = qty != 0
            nav = (
                cash.sum()
                + self.claims.sum()
                + self.idle().sum()
                + self.reserve
                + np.dot(qty[used], px[used])
            )
            res = band.clear_capped_raw_open(
                clear,
                intents,
                pos,
                cash,
                px,
                buy,
                sell,
                star,
                date,
                symbols,
                signal_inventory=signal_inventory,
                pending=self.pending,
                limit_cents=self.limit(nav),
            )
            self.cap_log(res.decision)
            preview, final = res.preview_sold_by_security, res.selected_sold_by_security
            for j in sorted(
                set(final)
                | set(preview or {})
                | {j for j, v in intents.items() if (v < 0).any()}
            ):
                self.log["raw_sold"].append(
                    (
                        self.i,
                        j,
                        None if preview is None else preview.get(j, 0),
                        final.get(j, 0),
                    )
                )
            return res.clearing

        with override(self, "clear", capped):
            return super().quoted_pool(choices, obligations, signal_inventory)

    def two_step(self, choices, obligations):
        if not self.capped:
            return super().two_step(choices, obligations)
        freeze = fc._freeze_close_buys

        def capped(
            mode,
            cash,
            claims,
            hold,
            pending,
            rot,
            opens,
            closes,
            up,
            star,
            codes,
            date,
            rate,
            multiple,
        ):
            orders = freeze(
                mode,
                cash,
                claims,
                hold,
                pending,
                rot,
                opens,
                closes,
                up,
                star,
                codes,
                date,
                rate,
                multiple,
            )
            # Preserve sub-cent corporate-action cash and receivables in the aggregate NAV.
            from proxy_marks51 import marked_stock, select

            marks = self.m.cl[self.i]
            stock = marked_stock(marks, hold, pending)
            nav = (
                self.cash.sum()
                + self.claims.sum()
                + self.idle().sum()
                + self.reserve
                + (sum(cash) - sum(native.cents(self.cash))) / 100
                + stock
            )
            frozen, decision = select(
                orders, cash, hold, pending, closes, marks, star, self.limit(nav), stock
            )
            self.cap_log(decision)
            return frozen

        with override(fc, "_freeze_close_buys", capped):
            return super().two_step(choices, obligations)

    def step(self, i):
        old = self.corridor
        offset = len(self.log["transfers"])
        super().step(i)
        s = np.array(self.log["sleeves"][-len(self.cash) :])[:, 2:]
        r, h = band.corridor_leg_cents(s[:, 0], s[:, 2], s[:, 3], s[:, 1], self.rs)
        width = None
        outside = False
        if i < self.b and self.policy != "drift":
            width = (
                band.adaptive_width(self.width, self.mult[i])
                if self.policy == "adaptive"
                else self.width[int(self.date[:4])]
                if self.policy == "frequency"
                else self.width
            )
            lo, hi = band.h5_bounds(self.target, width)
            outside = r / (r + h) <= (100 - hi) / 100 or r / (r + h) >= (100 - lo) / 100
            self.corridor = band.close_instruction(
                self.corridor, r, h, self.target, width
            )
        sent = net = 0
        for _, p, event, c in self.log["transfers"][offset:]:
            if event == "withheld":
                sent += c
                net += c if p >= self.rs else -c
        event = band.new_instruction_day(
            old, self.corridor, sent, ordinary_close=i < self.b
        )
        self.log["corridor"].append(
            (
                i,
                r,
                h,
                width,
                outside,
                event,
                self.corridor.direction,
                self.corridor.remaining_cents,
                sent,
                net / 100,
            )
        )
        if self.reserve:
            row = list(self.log["daily"][-1])
            row[2] += self.reserve
            row[3] += self.reserve
            self.log["daily"][-1] = tuple(row)


def gridkey(a):
    return f"grid/p{a.phase}/t{a.target_pct:02d}/{a.policy}/" + (
        "drift" if a.base_width_pp is None else f"w{a.base_width_pp:02d}"
    )


def diagkey(a, capped):
    return (
        f"diagnostics/{a.clock}/p{a.phase}/s{a.ridge_sleeves}_{a.ridge_seats}_{a.budget}/"
        + ("capped" if capped else "original")
    )


def jsonwrite(path, data):
    path.write_text(
        json.dumps(
            data,
            default=lambda x: x.item() if isinstance(x, np.generic) else str(x),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )


def run_book(ctx, key, **kwargs):
    directory = OUT / key
    if (directory / "receipt.json").exists():
        return
    b = Book(ctx, **kwargs)
    for i in range(b.a, b.b + 1):
        b.step(i)
    frames = {
        name: pd.DataFrame.from_records(b.log.pop(name, []), columns=cols.split())
        for name, cols in (SCHEMA | EXTRA).items()
        if name
        in (
            "daily",
            "orders",
            "custody",
            "flows",
            "actions",
            "transfers",
            "budgets",
            "selections",
            "sleeves",
            "corridor",
            "caps",
            "raw_sold",
            "original_plan",
        )
    }
    from audit51 import audit

    errors = audit(b, frames)
    temp = directory.with_name(directory.name + f".{os.getpid()}.tmp")
    temp.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name, frame in frames.items():
        if frame.empty and name in ("caps", "raw_sold", "original_plan"):
            continue
        path = temp / (name + ".parquet")
        frame.to_parquet(path, index=False, compression="zstd")
        hashes[path.name] = digest(path)
    jsonwrite(
        temp / "receipt.json",
        dict(
            key=key,
            params=kwargs,
            registration=digest(ROOT / "registration.sha256"),
            inputs=digest(EP50 / "followup_r1/results/F0/input_hashes.csv"),
            audit=errors,
            files=hashes,
        ),
    )
    os.rename(temp, directory)

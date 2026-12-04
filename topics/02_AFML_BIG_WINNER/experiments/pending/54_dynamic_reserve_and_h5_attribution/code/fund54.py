"""Cent ownership of the dynamic ETF reserve. Fund orders and dates follow EP52."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from numbers import Integral

from contract54 import ep53


def pair(values):
    if len(values) != 2 or any(not isinstance(v, Integral) or isinstance(v, bool) or v < 0 for v in values):
        raise ValueError("Expected nonnegative Ridge and H5 integer amounts")
    return tuple(int(v) for v in values)


def allocate_nav(amount, live, gross, identified=(0, 0)):
    """Fallback is explicit and auditable. Use only for balances with an identified origin."""
    if not isinstance(amount, Integral) or isinstance(amount, bool) or amount < 0:
        raise ValueError("Expected nonnegative NAV in cents")
    live, identified, gross = pair(live), pair(identified), pair(gross)
    if not amount:
        return (0, 0), "empty"
    for weights, source in ((live, "live"), (identified, "identified_units"),
                            (gross, "gross_contributions"), ((70, 30), "initial_70_30")):
        if sum(weights):
            return tuple(ep53.allocate_cents(amount, weights)), source


@dataclass(frozen=True)
class DividendRecord:
    units: int
    weights: tuple
    source: str


class FundDividends:
    """Record, accrue, then convert the exact same entitlement to cash on payment."""

    def __init__(self):
        self.records = {}
        self.receivables = {}
        self.paid = set()

    def record(self, event_id, units, unit_owner_weights, gross):
        if event_id in self.records or isinstance(units, bool) or not isinstance(units, Integral) or units < 0:
            raise ValueError("Duplicate record date or invalid units")
        owners, gross = pair(unit_owner_weights), pair(gross)
        weights, source = (owners, "record_owners") if sum(owners) else (
            (gross, "gross_contributions") if sum(gross) else ((70, 30), "initial_70_30"))
        self.records[event_id] = DividendRecord(units, weights, source)

    def accrue(self, event_id, distribution_cny_per_unit):
        if event_id not in self.records or event_id in self.receivables or event_id in self.paid:
            raise ValueError("Dividend must accrue once against a record-date position")
        record = self.records[event_id]
        try:
            rate = Decimal(str(distribution_cny_per_unit))
        except InvalidOperation as exc:
            raise ValueError("Invalid per-unit distribution") from exc
        if not rate.is_finite() or rate <= 0:
            raise ValueError("Expected a positive per-unit distribution")
        net_cents = int((100 * rate * int(record.units)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        allocation = tuple(ep53.allocate_cents(net_cents, record.weights))
        self.receivables[event_id] = allocation
        return allocation

    def pay(self, event_id):
        if event_id not in self.receivables:
            raise ValueError("Missing or already converted entitlement")
        amount = self.receivables.pop(event_id)
        self.paid.add(event_id)
        return amount

    def outstanding(self):
        return tuple(sum(a[i] for a in self.receivables.values()) for i in range(2))


def mark_free_pool(nav_cents, common_basis, gross, *, receivables=(0, 0), cash_from_dividends=(0, 0),
                   residual_unit_nav=0, residual_unit_owners=(0, 0)):
    """Remove owned receivables and today's paid cash before marking the common pool.

    common_basis excludes these protected amounts. At the next opening paid cash
    becomes free cash of its owners. NAV excludes all assigned stock refunds.
    """
    fixed = tuple(a + b for a, b in zip(pair(receivables), pair(cash_from_dividends)))
    nav_cents, residual_unit_nav = pair((nav_cents, residual_unit_nav))
    remaining = nav_cents - sum(fixed) - residual_unit_nav
    if remaining < 0:
        raise ValueError("Owned fund amounts exceed the reconciled free pool")
    residual, residual_source = allocate_nav(residual_unit_nav, (0, 0), gross, residual_unit_owners)
    shared, basis = allocate_nav(remaining, common_basis, gross)
    return (tuple(a + b + c for a, b, c in zip(shared, fixed, residual)),
            {"common": basis, "residual": residual_source})

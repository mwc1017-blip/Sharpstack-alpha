"""Broker boundary.

`Broker` is the interface a future adapter would implement. The only implementation here is
`SimBroker`, which keeps its own books (cash, positions, fills) independently of SharpStack's
accounting, so reconciliation compares two separately computed records, as it would against a
real broker statement.

There is no live adapter, no network code and no credential handling in this package, and
`make_broker("live")` raises. A live adapter would be a separate process outside this repo and
outside any AI agent's reach (docs/CAPITAL_MANAGEMENT.md); adding one needs Matt's written
authorization and a separate review.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .limits import LiveExecutionDisabled


@dataclass(frozen=True)
class Order:
    client_id: str          # deterministic: f"{date}-{symbol}-{side}" so a retry cannot double-submit
    symbol: str
    side: str               # "buy" | "sell"
    qty: float
    ref_price: float        # price used for sizing (not the fill price)


@dataclass(frozen=True)
class Fill:
    fill_id: str
    client_id: str
    symbol: str
    side: str
    qty: float
    price: float
    fee: float
    ts: str


class Broker:
    environment = "abstract"

    def cash(self) -> float: ...
    def positions(self) -> dict[str, float]: ...
    def submit(self, order: Order, price: float, cost_bps: float, ts: str) -> Fill | None: ...
    def fills(self) -> list[Fill]: ...
    def open_orders(self) -> list: ...


@dataclass
class SimBroker(Broker):
    starting_cash: float
    environment: str = "paper"
    _cash: float = field(init=False)
    _pos: dict = field(default_factory=dict, init=False)
    _fills: list = field(default_factory=list, init=False)
    _seen: set = field(default_factory=set, init=False)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1), init=False)

    def __post_init__(self):
        self._cash = self.starting_cash

    def cash(self) -> float:
        return self._cash

    def positions(self) -> dict[str, float]:
        return {s: q for s, q in self._pos.items() if abs(q) > 1e-12}

    def fills(self) -> list[Fill]:
        return list(self._fills)

    def open_orders(self) -> list:
        return []                               # the simulator fills or rejects immediately

    def deposit(self, amount: float) -> None:
        """Manual funding, as Matt would do at a real broker. Never called by strategy code."""
        self._cash += amount

    def submit(self, order: Order, price: float, cost_bps: float, ts: str) -> Fill | None:
        if order.client_id in self._seen:      # idempotent: same client id never fills twice
            return None
        self._seen.add(order.client_id)
        slip = price * cost_bps / 1e4
        px = price + slip if order.side == "buy" else price - slip
        fee = 0.0                               # costs are in the price (fee + spread + impact)
        held = self._pos.get(order.symbol, 0.0)
        qty = order.qty if order.side == "buy" else min(order.qty, held)
        if order.side == "buy" and qty * px > self._cash + 1e-9:
            qty = max(self._cash, 0.0) / px    # never borrow
        if qty <= 0:
            return None
        self._pos[order.symbol] = held + (qty if order.side == "buy" else -qty)
        self._cash += -qty * px if order.side == "buy" else qty * px
        f = Fill(f"F{next(self._ids)}", order.client_id, order.symbol, order.side, qty, px, fee, ts)
        self._fills.append(f)
        return f


def make_broker(environment: str, starting_cash: float) -> Broker:
    if environment == "paper":
        return SimBroker(starting_cash)
    raise LiveExecutionDisabled(f"environment {environment!r} is not available: simulation only")

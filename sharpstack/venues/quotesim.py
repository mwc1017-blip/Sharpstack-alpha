"""QuoteSimBroker: a paper broker for any venue whose fills are priced by an executable-price
model (Jupiter route quotes, order-book walks). It keeps its own record of cash, positions and
fills, independent of SharpStack's FIFO book, so CapitalAccount reconciliation compares two
separately computed records, exactly as with a real broker."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from ..capital.broker import Broker, Fill, Order


@dataclass
class QuoteSimBroker(Broker):
    pricer: callable
    venue: str
    environment: str = "paper"
    _cash: float = 0.0
    _pos: dict = field(default_factory=dict)
    _fills: list = field(default_factory=list)
    _seen: set = field(default_factory=set)
    quotes: list = field(default_factory=list)      # every pricing attempt, for the ledger/report
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def cash(self) -> float:
        return self._cash

    def positions(self) -> dict[str, float]:
        return {s: q for s, q in self._pos.items() if q > 1e-12}

    def fills(self) -> list[Fill]:
        return list(self._fills)

    def open_orders(self) -> list:
        return []

    def deposit(self, amount: float) -> None:
        self._cash += amount

    def submit(self, order: Order, price: float, cost_bps: float, ts: str):
        if order.client_id in self._seen:
            return None
        self._seen.add(order.client_id)
        if order.side == "buy":
            usd = min(order.qty * order.ref_price, self._cash)
            pf = self.pricer(order.symbol, "buy", usd / order.ref_price if order.ref_price else 0.0, usd=usd) \
                if _takes_usd(self.pricer) else self.pricer(order.symbol, "buy", usd / order.ref_price)
        else:
            pf = self.pricer(order.symbol, "sell", min(order.qty, self._pos.get(order.symbol, 0.0)))
        self.quotes.append({"ts": ts, "client_id": order.client_id, "venue": self.venue, "ok": pf.ok,
                            "reason": pf.reason, "qty": pf.qty, "price": pf.price, "meta": pf.meta})
        if not pf.ok or pf.qty <= 0:
            return None
        notional = pf.qty * pf.price
        if order.side == "buy":
            if notional > self._cash + 1e-6:
                return None
            self._cash -= notional
            self._pos[order.symbol] = self._pos.get(order.symbol, 0.0) + pf.qty
        else:
            self._cash += notional
            self._pos[order.symbol] = self._pos.get(order.symbol, 0.0) - pf.qty
        f = Fill(f"{self.venue}-F{next(self._ids)}", order.client_id, order.symbol, order.side, pf.qty, pf.price, 0.0, ts)
        self._fills.append(f)
        return f


def _takes_usd(pricer) -> bool:
    import inspect
    try:
        return "usd" in inspect.signature(pricer).parameters
    except (TypeError, ValueError):
        return False

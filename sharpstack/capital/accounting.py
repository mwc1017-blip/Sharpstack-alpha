"""FIFO lot accounting: realized and unrealized P/L, tax lots, transaction history.

Cost basis includes the buy price after costs; proceeds are the sell price after costs, so fees
and slippage are inside the numbers, the way a broker's 1099-B reports them. Holding period
over 365 days is long-term. This is record keeping, not tax advice: Matt's tax preparer decides
how lots are reported (US rules for crypto and securities differ, e.g. wash sales).
"""

from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

from .broker import Fill


@dataclass
class Lot:
    symbol: str
    qty: float
    price: float
    acquired: str


@dataclass
class Book:
    open_lots: dict[str, list[Lot]] = field(default_factory=dict)
    closed: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    cash: float = 0.0
    deposits: float = 0.0

    def deposit(self, amount: float, ts: str) -> None:
        self.cash += amount
        self.deposits += amount
        self.history.append({"ts": ts, "type": "deposit", "symbol": "", "side": "", "qty": 0,
                             "price": 0, "amount": round(amount, 2), "fill_id": ""})

    def withdraw(self, amount: float, ts: str) -> None:
        self.cash -= amount
        self.deposits -= amount
        self.history.append({"ts": ts, "type": "withdrawal", "symbol": "", "side": "", "qty": 0,
                             "price": 0, "amount": round(-amount, 2), "fill_id": ""})

    def apply(self, f: Fill) -> None:
        lots = self.open_lots.setdefault(f.symbol, [])
        if f.side == "buy":
            lots.append(Lot(f.symbol, f.qty, f.price, f.ts))
            self.cash -= f.qty * f.price + f.fee
        else:
            left = f.qty
            while left > 1e-12:
                if not lots:
                    raise ValueError(f"sell of {f.symbol} exceeds held quantity (fill {f.fill_id})")
                lot = lots[0]
                q = min(left, lot.qty)
                proceeds, basis = q * f.price, q * lot.price
                days = (_d(f.ts) - _d(lot.acquired)).days
                self.closed.append({"symbol": f.symbol, "qty": q, "acquired": lot.acquired[:10],
                                    "disposed": f.ts[:10], "proceeds": proceeds, "cost_basis": basis,
                                    "gain": proceeds - basis, "term": "long" if days > 365 else "short",
                                    "fill_id": f.fill_id})
                lot.qty -= q
                left -= q
                if lot.qty <= 1e-12:
                    lots.pop(0)
            self.cash += f.qty * f.price - f.fee
        self.history.append({"ts": f.ts, "type": "trade", "symbol": f.symbol, "side": f.side,
                             "qty": f.qty, "price": f.price,
                             "amount": round((-1 if f.side == "buy" else 1) * f.qty * f.price - f.fee, 2),
                             "fill_id": f.fill_id})

    def fee_in_kind(self, symbol: str, qty: float, ts: str, ref: str) -> None:
        """A fee charged in the asset itself: the lots shrink FIFO with zero proceeds."""
        self.apply(Fill(f"fee-{ref}", ref, symbol, "sell", qty, 0.0, 0.0, ts))
        self.history[-1]["type"] = "fee"

    def fee_in_cash(self, amount: float, ts: str, ref: str) -> None:
        self.cash -= amount
        self.history.append({"ts": ts, "type": "fee", "symbol": "", "side": "", "qty": 0, "price": 0,
                             "amount": round(-amount, 2), "fill_id": ref})

    def positions(self) -> dict[str, float]:
        return {s: sum(lt.qty for lt in v) for s, v in self.open_lots.items() if sum(lt.qty for lt in v) > 1e-12}

    def realized(self) -> float:
        return sum(c["gain"] for c in self.closed)

    def unrealized(self, marks: dict[str, float]) -> float:
        return sum(lt.qty * (marks[s] - lt.price) for s, v in self.open_lots.items() for lt in v)

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + sum(q * marks[s] for s, q in self.positions().items())

    def export(self, out: Path) -> dict:
        """Writes tax_lots.csv (Form 8949-style columns) and transactions.csv."""
        out.mkdir(parents=True, exist_ok=True)
        with open(out / "tax_lots.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["description", "date_acquired", "date_sold", "proceeds", "cost_basis", "gain_or_loss", "term", "fill_id"])
            for c in self.closed:
                w.writerow([f"{c['qty']:.8f} {c['symbol']}", c["acquired"], c["disposed"], f"{c['proceeds']:.2f}",
                            f"{c['cost_basis']:.2f}", f"{c['gain']:.2f}", c["term"], c["fill_id"]])
        with open(out / "transactions.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["ts", "type", "symbol", "side", "qty", "price", "amount", "fill_id"])
            w.writeheader()
            w.writerows(self.history)
        by_term = {t: round(sum(c["gain"] for c in self.closed if c["term"] == t), 2) for t in ("short", "long")}
        return {"closed_lots": len(self.closed), "realized_by_term": by_term}


def _d(ts: str) -> dt.date:
    return dt.date.fromisoformat(ts[:10])

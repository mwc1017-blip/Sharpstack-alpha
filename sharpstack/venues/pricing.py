"""Executable-price models for simulated fills.

A pricer answers: "if this order were sent now, what would it get?" using data that a real order
would face (a Jupiter route quote, or the venue's current order book), plus explicit extra
costs that the quote does not contain. The fill is still simulated: no order or transaction is
ever created.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..collect.net import Net

JUP = "https://api.jup.ag"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDC_DECIMALS = 6


@dataclass
class PricedFill:
    ok: bool
    qty: float                 # units of the asset bought or sold
    price: float               # USD per unit, after every modelled cost
    reason: str | None = None
    meta: dict = field(default_factory=dict)


def walk_book(levels: list, qty: float) -> tuple[float, float]:
    """Average price and filled quantity for taking `qty` from price levels [[price, size], ...]
    (asks for a buy, bids for a sell), best level first."""
    left, cost = qty, 0.0
    for lvl in levels:
        px, sz = float(lvl[0]), float(lvl[1])
        take = min(left, sz)
        cost += take * px
        left -= take
        if left <= 1e-12:
            break
    filled = qty - max(left, 0.0)
    return (cost / filled if filled > 0 else 0.0), filled


@dataclass
class BookPricer:
    """Fills by walking an order book snapshot. `book_fn(symbol)` returns {"bids": [...], "asks": [...]}.
    Unfillable remainder (book too thin) is not filled: partial fills are real."""
    book_fn: callable
    taker_fee_bps: float
    latency_bps: float = 5.0

    def __call__(self, symbol: str, side: str, qty: float) -> PricedFill:
        book = self.book_fn(symbol) or {}
        levels = book.get("asks" if side == "buy" else "bids") or []
        if not levels:
            return PricedFill(False, 0.0, 0.0, "no_book")
        avg, filled = walk_book(levels, qty)
        if filled <= 0:
            return PricedFill(False, 0.0, 0.0, "no_liquidity")
        adj = (self.taker_fee_bps + self.latency_bps) / 1e4
        px = avg * (1 + adj) if side == "buy" else avg * (1 - adj)
        return PricedFill(True, filled, px, None if filled >= qty - 1e-12 else "partial",
                          {"book_avg": avg, "levels_used": len(levels)})


@dataclass
class JupiterPricer:
    """Fills priced from a Jupiter quote (keyless, no taker: a quote only, never a transaction).

    symbol = token mint. Buys spend USDC; sells receive USDC. `decimals(mint)` gives the token's
    decimals (from the on-chain mint account). Extra modelled costs on top of the quote:
    network + priority fee in USD per transaction and an adverse-move haircut for the seconds
    between quote and landing (MEV / latency)."""
    net: Net
    decimals: callable
    tx_cost_usd: float = 0.05
    haircut_bps: float = 50.0

    def quote(self, input_mint: str, output_mint: str, amount_raw: int) -> dict:
        r = self.net.get(f"{JUP}/swap/v2/order?inputMint={input_mint}&outputMint={output_mint}"
                         f"&amount={int(amount_raw)}&slippageBps=100")
        return r

    def __call__(self, symbol: str, side: str, qty: float, usd: float | None = None) -> PricedFill:
        dec = self.decimals(symbol)
        if dec is None:
            return PricedFill(False, 0.0, 0.0, "unknown_decimals")
        if side == "buy":
            spend = usd if usd is not None else qty            # buys are sized in USD
            r = self.quote(USDC, symbol, round(spend * 10 ** USDC_DECIMALS))
            b = r.get("body") or {}
            out = int(b.get("outAmount") or 0)
            if r.get("error") or not out:
                return PricedFill(False, 0.0, 0.0, b.get("errorMessage") or r.get("error") or "no_route", {"quote": b})
            got = out / 10 ** dec * (1 - self.haircut_bps / 1e4)
            cost = spend + self.tx_cost_usd
            return PricedFill(True, got, cost / got, None, _meta(b))
        r = self.quote(symbol, USDC, round(qty * 10 ** dec))
        b = r.get("body") or {}
        out = int(b.get("outAmount") or 0)
        if r.get("error") or not out:
            return PricedFill(False, 0.0, 0.0, b.get("errorMessage") or r.get("error") or "no_route", {"quote": b})
        usd_out = out / 10 ** USDC_DECIMALS * (1 - self.haircut_bps / 1e4) - self.tx_cost_usd
        return PricedFill(True, qty, max(usd_out, 0.0) / qty, None, _meta(b))


def _meta(b: dict) -> dict:
    return {k: b.get(k) for k in ("inAmount", "outAmount", "priceImpact", "feeBps", "router", "inUsdValue", "outUsdValue")}

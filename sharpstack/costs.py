"""Deterministic execution-cost model. All numbers are labelled estimates with a basis.

Per-side cost in basis points = fee + half_spread(ADV tier) + impact + latency.

- fee_bps 10: Binance spot base-tier taker fee 0.10% (no BNB discount assumed).
- half_spread tiers: ESTIMATE. Daily data has no quotes. Tiers are set
  conservatively wide for a top-30 Binance USDT pair; `cost_mult` stresses them.
- impact: square-root law, impact = Y * sigma_daily * sqrt(notional / ADV), Y = 1.
- latency_bps 5: ESTIMATE of adverse drift between the daily close signal and the fill.
- Orders larger than max_adv_frac of ADV are clipped (partial fill); the clipped
  part is recorded as a failed order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SPREAD_TIERS = [(1e9, 1.0), (1e8, 2.0), (2e7, 5.0), (5e6, 10.0), (0.0, 25.0)]


@dataclass(frozen=True)
class CostModel:
    fee_bps: float = 10.0
    latency_bps: float = 5.0
    impact_y: float = 1.0
    max_adv_frac: float = 0.02
    cost_mult: float = 1.0  # stress multiplier applied to spread+impact+latency+fee
    spread_mult: float = 1.0  # stress multiplier on the half-spread only
    min_order_usd: float = 0.0  # venue minimum order notional; smaller orders are not placed
    fixed_usd: float = 0.0      # fixed cost per fill (network fee, priority fee), charged in cash

    def half_spread_bps(self, adv: float) -> float:
        for floor, bps in SPREAD_TIERS:
            if adv >= floor:
                return bps
        return SPREAD_TIERS[-1][1]

    def per_side_bps(self, notional: float, adv: float, sigma: float) -> float:
        impact = 1e4 * self.impact_y * sigma * math.sqrt(max(notional, 0.0) / adv) if adv > 0 else 500.0
        return self.cost_mult * (self.fee_bps + self.spread_mult * self.half_spread_bps(adv) + impact + self.latency_bps)

    def clip(self, notional: float, adv: float) -> float:
        cap = self.max_adv_frac * adv
        return min(abs(notional), cap)

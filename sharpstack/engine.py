"""Deterministic simulated execution and portfolio accounting.

One code path for backtests, walk-forward and forward paper trading.

Timeline for day i:
  1. open i  : execute orders decided at close i-1 (sells first, then buys, no leverage).
               Fill = open_i adjusted by the per-side cost (fee+spread+impact+latency).
               No bar / bad bar -> order fails and is retried next day.
               Symbol delisted (no further bars) -> forced exit at last close minus a haircut.
               Order larger than max_adv_frac*ADV -> partial fill, remainder recorded as failed.
  2. close i : mark to market (last good close for bad bars).
  3. risk    : drawdown kill switch (flatten + halt), recorded.
  4. close i : data gate; if it passes and it is a decision day, strategy targets at close i
               (View cannot see past i) -> risk filter (caps, liquidity, bad bars) -> orders
               pending for open i+1. Every signal and every rejected signal is recorded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .costs import CostModel
from .market import Panel
from .strategies import Strategy

EPS = 1e-12
MAJORS = frozenset({"BTCUSDT", "ETHUSDT"})


@dataclass
class RiskLimits:
    max_weight: float = 0.35        # per position, alts
    major_max_weight: float = 1.0   # per position for MAJORS (deepest books on the venue)
    max_gross: float = 1.0          # no leverage, long-only spot
    min_adv: float = 5e6            # USD quote volume; below this new buys are rejected
    min_trade_frac: float = 0.02    # ignore rebalancing adjustments smaller than 2% of equity
    kill_dd: float | None = 0.40    # flatten and halt at this drawdown from peak (None = off)
    delist_haircut: float = 0.05


@dataclass
class Result:
    strategy_id: str
    dates: list[str]
    equity: list[float]
    trades: list[dict]
    events: list[dict]
    exposure: list[float]
    counts: dict = field(default_factory=dict)
    final_positions: dict = field(default_factory=dict)
    halted_on: str | None = None

    @property
    def returns(self) -> list[float]:
        e = self.equity
        return [e[i] / e[i - 1] - 1 for i in range(1, len(e))]


class Portfolio:
    def __init__(self, panel: Panel, strategy: Strategy, costs: CostModel | None = None,
                 limits: RiskLimits | None = None, capital: float = 100_000.0,
                 record_events: bool = True, exec_delay: int = 0):
        self.p = panel
        self.s = strategy
        self.c = costs or CostModel()
        self.lim = limits or RiskLimits()
        self.cash = capital
        self.capital0 = capital
        self.qty: dict[str, float] = {}
        self.cost_basis: dict[str, float] = {}   # total cost incl. costs, for realized P/L
        self.opened: dict[str, str] = {}
        self.last_px: dict[str, float] = {}
        self.pending: dict[str, float] | None = None
        self.exec_delay = exec_delay      # extra whole days between decision and fill (stress)
        self.queue: list[tuple[int, dict[str, float]]] = []  # (first executable index, targets)
        self.state: dict = {}
        self.peak = capital
        self.equity = capital
        self.halted_on: str | None = None
        self.trades: list[dict] = []
        self.events: list[dict] = []
        self.record = record_events
        self.counts = {"signals": 0, "signals_rejected": 0, "fills": 0, "orders_failed": 0,
                       "partial_fills": 0, "forced_delist_exits": 0, "data_gate_failed": 0,
                       "orders_below_min": 0, "fixed_costs_usd": 0.0}
        self.realized = 0.0
        self.costs_paid = 0.0

    # ---------- helpers ----------
    def _ev(self, kind: str, date: str, **kw) -> None:
        if self.record:
            self.events.append({"kind": kind, "date": date, "strategy": self.s.id, **kw})

    def weights(self) -> dict[str, float]:
        if self.equity <= EPS:
            return {}
        return {s: q * self.last_px[s] / self.equity for s, q in self.qty.items() if q > EPS}

    def _sell(self, sym: str, units: float, px: float, date: str, reason: str) -> None:
        proceeds = units * px
        frac = units / self.qty[sym]
        basis = self.cost_basis[sym] * frac
        pnl = proceeds - basis
        self.cash += proceeds
        self.qty[sym] -= units
        self.cost_basis[sym] -= basis
        self.realized += pnl
        if self.qty[sym] <= EPS * max(1.0, units):
            self.trades.append({"symbol": sym, "opened": self.opened.pop(sym, None), "closed": date,
                                "exit_px": px, "pnl": pnl, "reason": reason,
                                "ret": pnl / basis if basis > 0 else 0.0})
            for d in (self.qty, self.cost_basis):
                d.pop(sym, None)
        else:
            self.trades.append({"symbol": sym, "opened": self.opened.get(sym), "closed": date,
                                "exit_px": px, "pnl": pnl, "reason": reason + "_partial",
                                "ret": pnl / basis if basis > 0 else 0.0})

    # ---------- the day ----------
    def execute(self, i: int) -> None:
        date = self.p.dates[i]
        for sym in sorted(self.qty):
            if i > self.p.last[sym]:  # delisted: archive has no further bars
                px = self.last_px[sym] * (1 - self.lim.delist_haircut)
                self._sell(sym, self.qty[sym], px, date, "forced_delist_exit")
                self.counts["forced_delist_exits"] += 1
                self._ev("forced_delist_exit", date, symbol=sym, px=px)
        ready = [q for q in self.queue if q[0] <= i]
        if ready:
            self.pending = ready[-1][1]  # the newest decision that is executable today wins
            self.queue = [q for q in self.queue if q[0] > i]
        if self.pending is None:
            return
        eq_prev = self.equity
        if eq_prev <= 0:
            self.pending = None
            return
        targets = self.pending
        carry: dict[str, float] = {}
        orders = []
        for sym in sorted(set(targets) | set(self.qty)):
            w = targets.get(sym, 0.0)
            cur = self.qty.get(sym, 0.0) * self.last_px.get(sym, 0.0)
            delta = w * eq_prev - cur
            full_exit = w == 0.0 and self.qty.get(sym, 0.0) > EPS
            new_entry = cur <= EPS and w > 0
            if not (full_exit or new_entry) and abs(delta) < self.lim.min_trade_frac * eq_prev:
                continue
            orders.append((sym, w, delta, full_exit))
        # sells first so their cash funds buys
        orders.sort(key=lambda o: o[2] > 0)
        for sym, w, delta, full_exit in orders:
            bar = self.p.bar(sym, i)
            if bar is None and i > self.p.last.get(sym, -1):
                self._ev("signal_rejected", date, symbol=sym, reason="delisted")
                continue
            selling = delta < 0 or full_exit
            # A suspect-jump bar has real prices (crashes, redenominations): exits may trade on
            # it, entries may not. Inconsistent or zero-volume bars are untradeable.
            usable = bar is not None and (bar.good or (selling and bar.reason == "suspect_jump"))
            if not usable:
                self.counts["orders_failed"] += 1
                self._ev("order_failed", date, symbol=sym, reason="no_bar" if bar is None else f"bad_bar:{bar.reason}")
                carry[sym] = w
                continue
            opx = bar.open
            fh = getattr(self.s, "fill_hour", 0)
            if fh:  # registered intraday fill time (E3): the open of that UTC hour on fill day i
                opx = self.p.open_at(sym, i, fh)
                if opx is None:
                    self.counts["orders_failed"] += 1
                    self._ev("order_failed", date, symbol=sym, reason=f"no_hourly_open_{fh:02d}")
                    carry[sym] = w
                    continue
            adv = self.p.adv(sym, i - 1)
            sigma = self.p.vol(sym, i - 1)
            notional = abs(delta)
            if full_exit:
                notional = self.qty[sym] * opx
            # Costs and liquidity caps are modelled for an account of the starting size: a
            # backtest that compounds to millions would otherwise be charged impact that a
            # $100k account never pays. Capacity above the starting size is not assessed.
            scale = min(1.0, self.capital0 / eq_prev) if eq_prev > 0 else 1.0
            filled = self.c.clip(notional * scale, adv) / scale
            if filled < notional - 1e-6:
                self.counts["partial_fills"] += 1
                self._ev("order_failed", date, symbol=sym, reason="adv_cap_partial",
                         requested=notional, filled=filled)
                carry[sym] = w
            if filled <= 0:
                continue
            if filled < self.c.min_order_usd:
                # venue minimum: the order is not placed (a dust position below it cannot be sold)
                self.counts["orders_below_min"] += 1
                self._ev("order_failed", date, symbol=sym, reason="below_venue_minimum", notional=round(filled, 2))
                continue
            if self.c.fixed_usd:
                if self.cash < self.c.fixed_usd and not (delta < 0 or full_exit):  # sells pay from proceeds
                    self.counts["orders_failed"] += 1
                    self._ev("order_failed", date, symbol=sym, reason="cash_below_fixed_fee")
                    continue
                self.cash -= self.c.fixed_usd
                self.costs_paid += self.c.fixed_usd
                self.counts["fixed_costs_usd"] += self.c.fixed_usd
            bps = self.c.per_side_bps(filled * scale, adv, sigma)
            if delta < 0 or full_exit:
                px = opx * (1 - bps / 1e4)
                units = min(self.qty.get(sym, 0.0), filled / opx)
                self.costs_paid += units * opx * bps / 1e4
                self._sell(sym, units, px, date, "signal_exit" if w == 0 else "rebalance")
            else:
                px = opx * (1 + bps / 1e4)
                spend = min(filled * (1 + bps / 1e4), self.cash)
                if spend <= EPS:
                    self.counts["orders_failed"] += 1
                    self._ev("order_failed", date, symbol=sym, reason="insufficient_cash")
                    continue
                units = spend / px
                self.costs_paid += spend - units * opx
                self.cash -= spend
                self.qty[sym] = self.qty.get(sym, 0.0) + units
                self.cost_basis[sym] = self.cost_basis.get(sym, 0.0) + spend
                self.opened.setdefault(sym, date)
            self.last_px[sym] = opx
            self.counts["fills"] += 1
            self._ev("fill", date, symbol=sym, side="sell" if (delta < 0 or full_exit) else "buy",
                     px=round(px, 10), notional=round(filled, 2), cost_bps=round(bps, 2))
        # any failure: keep the whole target set so the remainder is retried at the next open
        self.pending = dict(targets) if carry else None

    def mark(self, i: int) -> None:
        for sym in self.qty:
            b = self.p.bar(sym, i)
            if b is not None and b.good:
                self.last_px[sym] = b.close
            elif b is not None and b.reason == "suspect_jump":
                # conservative: take a suspect crash at face value, never a suspect spike
                self.last_px[sym] = min(b.close, self.last_px[sym])
        self.equity = self.cash + sum(q * self.last_px[s] for s, q in self.qty.items())
        self.peak = max(self.peak, self.equity)

    def risk(self, i: int) -> None:
        dd = 1 - self.equity / self.peak if self.peak > 0 else 0.0
        if self.lim.kill_dd is not None and self.halted_on is None and dd >= self.lim.kill_dd:
            self.halted_on = self.p.dates[i]
            self.pending = {}
            self.queue = []
            self._ev("kill_switch", self.p.dates[i], drawdown=round(dd, 4))

    def decide(self, i: int) -> None:
        date = self.p.dates[i]
        if self.halted_on is not None:
            if self.qty:
                self.pending = {}
                self.queue = []
            return
        if not self.s.is_rebalance_day(i):
            return
        v = self.p.view(i)
        universe = v.universe()
        ok, why = self.p.data_gate(i, universe)
        if not ok:
            self.counts["data_gate_failed"] += 1
            self._ev("data_gate_failed", date, reason=why)
            return
        raw = self.s.targets(v, self.weights(), self.state)
        if raw is None:
            return
        cur = self.weights()
        final: dict[str, float] = {}
        for sym, w in sorted(raw.items()):
            if w <= 0:
                continue
            reason = None
            if not v.good(sym):
                reason = "bad_or_missing_bar"
            elif sym not in cur and self.p.adv(sym, i) < self.lim.min_adv:
                reason = "illiquid"
            if reason:
                self.counts["signals_rejected"] += 1
                self._ev("signal_rejected", date, symbol=sym, target=round(w, 4), reason=reason)
                if sym in cur:
                    final[sym] = cur[sym]  # cannot act on it: keep what we hold
                continue
            cap = self.lim.major_max_weight if sym in MAJORS else self.lim.max_weight
            if w > cap:
                self._ev("signal_clipped", date, symbol=sym, target=round(w, 4), cap=cap)
                w = cap
            final[sym] = w
        gross = sum(final.values())
        if gross > self.lim.max_gross:
            final = {s: w * self.lim.max_gross / gross for s, w in final.items()}
        for sym in sorted(set(final) | set(cur)):
            a, b = cur.get(sym, 0.0), final.get(sym, 0.0)
            if (a == 0) != (b == 0) or abs(a - b) >= self.lim.min_trade_frac:
                self.counts["signals"] += 1
                self._ev("signal", date, symbol=sym, from_w=round(a, 4), to_w=round(b, 4))
        self.queue.append((i + 1 + self.exec_delay, final))

    def run(self, start: int, end: int) -> Result:
        dates, equity, expo = [], [], []
        for i in range(start, end + 1):
            if i > start:
                self.execute(i)
            self.mark(i)
            self.risk(i)
            self.decide(i)
            dates.append(self.p.dates[i])
            equity.append(self.equity)
            expo.append(sum(self.weights().values()))
        return Result(self.s.id, dates, equity, self.trades, self.events, expo,
                      dict(self.counts, realized_pnl=self.realized, costs_paid=self.costs_paid),
                      {s: round(w, 4) for s, w in self.weights().items()}, self.halted_on)


def backtest(panel: Panel, strategy: Strategy, start: str, end: str | None = None, **kw) -> Result:
    i0 = next(i for i, d in enumerate(panel.dates) if d >= start)
    i1 = len(panel.dates) - 1 if end is None else max(i for i, d in enumerate(panel.dates) if d <= end)
    return Portfolio(panel, strategy, **kw).run(i0, i1)

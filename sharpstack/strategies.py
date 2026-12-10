"""Deterministic strategies. Each maps a View (data <= close t) and current holdings
to target weights. No discretion, no LLM in the decision path.

All parameter grids are declared here, before any result is seen, and every
combination is a counted trial for the deflated Sharpe ratio.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field

from .market import View


@dataclass(kw_only=True)
class Strategy:
    family: str = ""
    params: dict = field(default_factory=dict)
    kind: str = "strategy"  # or "benchmark"
    rebalance_every: int = 1

    @property
    def id(self) -> str:
        p = ",".join(f"{k}={v}" for k, v in sorted(self.params.items()))
        return f"{self.family}({p})"

    def is_rebalance_day(self, t: int) -> bool:
        return t % self.rebalance_every == 0

    def targets(self, v: View, holdings: dict[str, float], state: dict) -> dict[str, float] | None:
        """Return target weights, or None to keep current holdings."""
        raise NotImplementedError


def _sma(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def _btc_trend_ok(v: View, n: int = 100) -> bool:
    c = v.closes("BTCUSDT", n)
    return c is not None and c[-1] > _sma(c)


@dataclass(kw_only=True)
class TsMomBTC(Strategy):
    """Long BTC when close > SMA(n), else cash."""

    family: str = "tsmom_btc"

    def targets(self, v, holdings, state):
        c = v.closes("BTCUSDT", self.params["sma"])
        if c is None:
            return None
        return {"BTCUSDT": 1.0} if c[-1] > _sma(c) else {}


@dataclass(kw_only=True)
class XSMomentum(Strategy):
    """Weekly: hold the top-k of the liquid universe by trailing `lookback`-day return."""

    family: str = "xs_mom"

    def targets(self, v, holdings, state):
        if self.params.get("trend_filter") and not _btc_trend_ok(v):
            return {}
        scored = [(r, s) for s in v.universe() if (r := v.ret(s, self.params["lookback"])) is not None]
        scored.sort(reverse=True)
        top = [s for _, s in scored[: self.params["k"]]]
        return {s: 1.0 / self.params["k"] for s in top}


@dataclass(kw_only=True)
class XSReversal(Strategy):
    """Every `rebalance_every` days: hold the bottom-k by trailing `lookback`-day return."""

    family: str = "xs_rev"

    def targets(self, v, holdings, state):
        scored = [(r, s) for s in v.universe() if (r := v.ret(s, self.params["lookback"])) is not None]
        scored.sort()
        low = [s for _, s in scored[: self.params["k"]]]
        return {s: 1.0 / self.params["k"] for s in low}


@dataclass(kw_only=True)
class Breakout(Strategy):
    """Donchian: enter on close > prior `entry`-day high, exit on close < prior `exit`-day low
    or close below entry*(1-stop). Max 10 positions at 10% each."""

    family: str = "breakout"
    slots: int = 10

    def targets(self, v, holdings, state):
        out = dict(holdings)
        entries = state.setdefault("entry_px", {})
        stop = self.params["stop"]
        for s in list(out):
            c = v.closes(s, self.params["exit"] + 1)
            if c is None:
                out.pop(s)  # cannot evaluate the exit rule (bad/missing bar): flatten
                entries.pop(s, None)
                continue
            last = c[-1]
            if last < min(c[:-1]) or (stop and last < entries.get(s, last) * (1 - stop)):
                out.pop(s)
                entries.pop(s, None)
        if len(out) < self.slots:
            cands = []
            for s in v.universe():
                if s in out:
                    continue
                c = v.closes(s, self.params["entry"] + 1)
                if c is not None and c[-1] > max(c[:-1]):
                    cands.append((v.ret(s, self.params["entry"]) or 0.0, s))
            cands.sort(reverse=True)
            for _, s in cands[: self.slots - len(out)]:
                out[s] = 1.0 / self.slots
                entries[s] = v.close(s)
        return {s: 1.0 / self.slots for s in out}


@dataclass(kw_only=True)
class FundingFilterBTC(Strategy):
    """E1: hold BTC unless perpetual funding is crowded (z >= threshold), then cash.
    z unknown (before enough funding history) = no evidence of crowding = hold."""

    family: str = "funding_btc"

    def targets(self, v, holdings, state):
        z = v.funding_z("BTCUSDT")
        return {} if z is not None and z >= self.params["z"] else {"BTCUSDT": 1.0}


@dataclass(kw_only=True)
class FundingFilterEW(Strategy):
    """E1: equal-weight liquid universe (as bench_ew_universe), each asset dropped to cash while its
    own funding z >= threshold. Unknown z = held. Weekly full rebalance like the benchmark; on other
    days it trades only when the set of held assets changes."""

    family: str = "funding_ew"

    def targets(self, v, holdings, state):
        u = v.universe()
        keep = sorted(s for s in u if not ((z := v.funding_z(s)) is not None and z >= self.params["z"]))
        prev = state.get("set")
        state["set"] = keep
        if v.t % 7 != 0 and prev == keep:
            return None
        return {s: 1.0 / len(u) for s in keep}


@dataclass(kw_only=True)
class OIBuildupBTC(Strategy):
    """E2: hold BTC; when 7-day OI change is above its trailing p-percentile while |7-day return| is
    below its trailing median, go to cash for h days. Unknown features = hold."""

    family: str = "oi_btc"

    def targets(self, v, holdings, state):
        f = v.oi("BTCUSDT")
        if f is not None and f["oi_pct"] > self.params["p"] and f["abs_r7"] < f["med_abs_r7"]:
            state["cash_until"] = v.t + self.params["hold"]
        return {} if v.t < state.get("cash_until", -1) else {"BTCUSDT": 1.0}


@dataclass(kw_only=True)
class TakerFlow(Strategy):
    """E3: every day, hold the top-k of the liquid universe by taker-buy share z over the lookback."""

    family: str = "taker_flow"

    def targets(self, v, holdings, state):
        L = self.params["lookback_d"]
        scored = sorted(((z, s) for s in v.universe() if (z := v.taker_z(s, L)) is not None), reverse=True)
        k = self.params["k"]
        return {s: 1.0 / k for _, s in scored[:k]}


@dataclass(kw_only=True)
class TakerFlowH1(TakerFlow):
    """E3 exactly as registered: same signal, filled at the 01:00 UTC open (decision at the 00:00
    close + 1 hour). Registered 2026-12-08 after the 00:00-fill variant; both count as trials."""

    family: str = "taker_flow_h1"
    fill_hour: int = 1


@dataclass(kw_only=True)
class ListingFilterEW(Strategy):
    """H4: the equal-weight liquid universe (as bench_ew_universe), minus any pair listed fewer than
    `exclude_days` days ago (by its first archive bar); excluded weight stays in cash."""

    family: str = "listing_ew"
    rebalance_every: int = 7

    def targets(self, v, holdings, state):
        u = v.universe()
        return {s: 1.0 / len(u) for s in u if v.listed_days(s) > self.params["exclude_days"]}



@dataclass(kw_only=True)
class FundingXS(Strategy):
    """H12: every 7 days hold the k universe members with the most negative mean funding over L days."""

    family: str = "funding_xs"
    rebalance_every: int = 7

    def targets(self, v, holdings, state):
        L, k = self.params["lookback_d"], self.params["k"]
        scored = sorted((m, s) for s in v.universe() if (m := v.funding_mean(s, L)) is not None)
        return {s: 1.0 / k for _, s in scored[:k]}

# ---------------- benchmarks ----------------

@dataclass(kw_only=True)
class Cash(Strategy):
    family: str = "bench_cash"
    kind: str = "benchmark"

    def targets(self, v, holdings, state):
        return {}


@dataclass(kw_only=True)
class HoldBTC(Strategy):
    family: str = "bench_btc_hold"
    kind: str = "benchmark"

    def targets(self, v, holdings, state):
        return {"BTCUSDT": 1.0}


@dataclass(kw_only=True)
class EqualWeight(Strategy):
    family: str = "bench_ew_universe"
    kind: str = "benchmark"
    rebalance_every: int = 7

    def targets(self, v, holdings, state):
        u = v.universe()
        return {s: 1.0 / len(u) for s in u}


@dataclass(kw_only=True)
class RandomK(Strategy):
    """Null model for selection strategies: k random universe members, same rebalance."""

    family: str = "bench_random_k"
    kind: str = "benchmark"
    rng: random.Random = field(default=None, repr=False)

    def targets(self, v, holdings, state):
        if self.rng is None:
            self.rng = random.Random(self.params["seed"])
        u = sorted(v.universe())
        pick = self.rng.sample(u, min(self.params["k"], len(u)))
        return {s: 1.0 / self.params["k"] for s in pick}


def research_grid(include_submissions: bool = True) -> list[Strategy]:
    """Every strategy configuration that counts as a trial. Declared before results.
    Registered research-repository submissions (sharpstack/submissions.py) are appended."""
    out: list[Strategy] = []
    for n in (20, 50, 100, 200):
        out.append(TsMomBTC(params={"sma": n}))
    for lb, k, tf in itertools.product((7, 14, 28, 56, 90), (3, 5, 10), (False, True)):
        out.append(XSMomentum(params={"lookback": lb, "k": k, "trend_filter": tf}, rebalance_every=7))
    for lb, k, rb in itertools.product((1, 3, 7), (3, 5, 10), (3, 7)):
        out.append(XSReversal(params={"lookback": lb, "k": k, "rebalance": rb}, rebalance_every=rb))
    for en, ex, st in itertools.product((20, 55), (10, 20), (0.0, 0.15)):
        out.append(Breakout(params={"entry": en, "exit": ex, "stop": st}))
    # E1 (H1, docs/PHASE2.md), registered 2026-12-08: +6 trials (60 -> 66)
    for z in (1.0, 1.5, 2.0):
        out.append(FundingFilterBTC(params={"z": z}))
    for z in (1.0, 1.5, 2.0):
        out.append(FundingFilterEW(params={"z": z}))
    # E2 (H2), registered 2026-12-08: +6 trials (66 -> 72)
    for p, h in itertools.product((0.9, 0.95), (3, 7, 14)):
        out.append(OIBuildupBTC(params={"p": p, "hold": h}))
    # E3 (H3), registered 2026-12-08: +6 trials (72 -> 78). Lookback 24h/72h/168h = 1/3/7 days.
    for k, lb in itertools.product((5, 10), (1, 3, 7)):
        out.append(TakerFlow(params={"k": k, "lookback_d": lb}))
    # E3 as registered (01:00 UTC fill), 2026-12-08: +6 trials (78 -> 84). The 00:00 variant stays.
    for k, lb in itertools.product((5, 10), (1, 3, 7)):
        out.append(TakerFlowH1(params={"k": k, "lookback_d": lb}))
    # H4 listing supply, registered 2026-12-08: +2 trials (84 -> 86)
    for n in (180, 365):
        out.append(ListingFilterEW(params={"exclude_days": n}))
    # H12 cross-sectional funding positioning (research task), 2026-12-08: +4 trials (86 -> 90)
    for k, lb in itertools.product((5, 10), (7, 30)):
        out.append(FundingXS(params={"k": k, "lookback_d": lb}))
    if include_submissions:
        from .submissions import strategies as submitted
        out += submitted()
    return out


def benchmarks() -> list[Strategy]:
    return [Cash(params={}), HoldBTC(params={}), EqualWeight(params={})]


def build(family: str, params: dict) -> Strategy:
    """Rebuild a strategy from its family and params (used by paper trading)."""
    for s in research_grid() + benchmarks():
        if s.family == family and s.params == params:
            return s
    if family == "bench_random_k":
        return RandomK(params=params, rebalance_every=params.get("rebalance", 7))
    raise KeyError(f"unknown strategy {family} {params}")

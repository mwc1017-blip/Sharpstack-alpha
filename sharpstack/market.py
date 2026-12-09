"""Aligned daily panel, data-quality gates, point-in-time universe.

Look-ahead protection: strategies never see the Panel. They get a `View`
bound to a date index `t`; every accessor refuses an index > t
(`LookAheadError`). Universe membership and liquidity at t use only bars <= t.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .data import load_bars

MAX_ABS_LOG_RET = math.log(4.0)  # a >4x or <1/4x close-to-close move is treated as suspect data


class LookAheadError(RuntimeError):
    pass


@dataclass
class Bar:
    open: float
    high: float
    low: float
    close: float
    quote_volume: float
    trades: float
    good: bool
    reason: str | None


def check_bar(row: dict, prev_close: float | None) -> tuple[bool, str | None]:
    o, h, lo, c = row["open"], row["high"], row["low"], row["close"]
    if min(o, h, lo, c) <= 0:
        return False, "non_positive_price"
    if lo > min(o, c) * (1 + 1e-9) or h < max(o, c) * (1 - 1e-9):
        return False, "ohlc_inconsistent"
    if row["quote_volume"] <= 0 or row["trades"] <= 0:
        return False, "zero_volume"
    if prev_close and abs(math.log(c / prev_close)) > MAX_ABS_LOG_RET:
        return False, "suspect_jump"
    return True, None


class Panel:
    """All symbols aligned on one calendar of UTC dates."""

    def __init__(self, raw: dict[str, list[dict]],
                 adv_window: int = 30, min_history: int = 90):
        dates = sorted({r["date"] for rows in raw.values() for r in rows})
        # Binance publishes each day's files over ~1-2 hours after 00:00 UTC. A trailing day
        # with markedly fewer symbols than the day before is incomplete: drop it, or symbols
        # not yet published would look delisted.
        cover: dict[str, int] = {}
        for rows in raw.values():
            for r in rows:
                cover[r["date"]] = cover.get(r["date"], 0) + 1
        self.dropped_incomplete: list[str] = []
        while len(dates) > 1 and cover[dates[-1]] < 0.95 * cover[dates[-2]]:
            self.dropped_incomplete.append(dates.pop())
        keep = set(dates)
        raw = {s: [r for r in rows if r["date"] in keep] for s, rows in raw.items()}
        raw = {s: rows for s, rows in raw.items() if rows}
        self.dates: list[str] = dates
        self.index = {d: i for i, d in enumerate(dates)}
        self.symbols: list[str] = sorted(raw)
        self.bars: dict[str, list[Bar | None]] = {}
        self.first: dict[str, int] = {}
        self.last: dict[str, int] = {}
        self.quality_failures: dict[str, int] = {}
        n = len(dates)
        for sym, rows in raw.items():
            arr: list[Bar | None] = [None] * n
            prev = None
            for r in rows:
                ok, why = check_bar(r, prev)
                arr[self.index[r["date"]]] = Bar(r["open"], r["high"], r["low"], r["close"],
                                                 r["quote_volume"], r["trades"], ok, why)
                if not ok:
                    self.quality_failures[why] = self.quality_failures.get(why, 0) + 1
                prev = r["close"]
            self.bars[sym] = arr
            idx = [i for i, b in enumerate(arr) if b is not None]
            self.first[sym], self.last[sym] = idx[0], idx[-1]
        self.adv_window = adv_window
        self.min_history = min_history
        self._ucache: dict = {}
        self.funding_z: dict[str, list] = {}  # set by funding.attach (E1); empty otherwise
        self.oi_feat: dict[str, list] = {}    # set by altdata.attach (E2)
        self.funding_mean: dict[int, dict] = {}  # set by funding.attach (H12): L -> sym -> mean
        self.taker_z: dict[int, dict] = {}    # set by altdata.attach (E3): lookback_days -> sym -> z
        self.hourly_open: dict[str, dict] = {}  # sym -> date -> {hour: open px} (E3 registered fill)
        self._adv = self._compute_adv()
        self._vol = self._compute_vol()

    def _compute_adv(self) -> dict[str, list[float]]:
        """Trailing median quote volume over adv_window bars, inclusive of t (known at close t)."""
        out = {}
        w = self.adv_window
        for sym, arr in self.bars.items():
            vals = [0.0] * len(arr)
            window: list[float] = []
            for i, b in enumerate(arr):
                window.append(b.quote_volume if (b and b.good) else 0.0)
                if len(window) > w:
                    window.pop(0)
                s = sorted(window)
                vals[i] = s[len(s) // 2]
            out[sym] = vals
        return out

    def _compute_vol(self) -> dict[str, list[float]]:
        """Trailing 30-bar stdev of daily log returns, known at close t."""
        out = {}
        for sym, arr in self.bars.items():
            vals = [0.05] * len(arr)
            rets: list[float] = []
            prev = None
            for i, b in enumerate(arr):
                if b and b.good and prev:
                    rets.append(math.log(b.close / prev))
                    if len(rets) > 30:
                        rets.pop(0)
                if b and b.good:
                    prev = b.close
                if len(rets) >= 10:
                    m = sum(rets) / len(rets)
                    vals[i] = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1))
            out[sym] = vals
        return out

    def bar(self, sym: str, i: int) -> Bar | None:
        arr = self.bars.get(sym)
        return arr[i] if arr is not None and 0 <= i < len(arr) else None

    def adv(self, sym: str, i: int) -> float:
        return self._adv[sym][i] if sym in self._adv else 0.0

    def vol(self, sym: str, i: int) -> float:
        return self._vol[sym][i] if sym in self._vol else 0.05

    def history_len(self, sym: str, i: int) -> int:
        return 0 if sym not in self.first or self.first[sym] > i else i - self.first[sym] + 1

    def universe(self, i: int, top_n: int = 30, min_adv: float = 5e6) -> list[str]:
        """Point-in-time liquid universe at close of day i. Uses only bars <= i."""
        key = (i, top_n, min_adv)
        if key in self._ucache:
            return list(self._ucache[key])
        cands = []
        for sym in self.symbols:
            b = self.bar(sym, i)
            if b is None or not b.good or self.history_len(sym, i) < self.min_history:
                continue
            a = self.adv(sym, i)
            if a >= min_adv:
                cands.append((a, sym))
        cands.sort(reverse=True)
        self._ucache[key] = tuple(s for _, s in cands[:top_n])
        return list(self._ucache[key])

    def data_gate(self, i: int, universe: list[str]) -> tuple[bool, str | None]:
        """Market-wide gate: refuse to trade on a day with broken reference data."""
        b = self.bar("BTCUSDT", i)
        if b is None or not b.good:
            return False, "btc_bar_missing_or_bad"
        if len(universe) < 5:
            return False, "universe_too_small"
        return True, None

    def open_at(self, sym: str, i: int, hour: int) -> float | None:
        """Open of the UTC hour `hour` on date i (the fill day); None if not recorded."""
        v = self.hourly_open.get(sym, {}).get(self.dates[i], {})
        return v.get(hour) if isinstance(v, dict) else None

    def view(self, i: int) -> "View":
        return View(self, i)

    @classmethod
    def load(cls, **kw) -> "Panel":
        return cls(load_bars(), **kw)


class View:
    """Read-only window onto the panel at close of day t. No access past t."""

    def __init__(self, panel: Panel, t: int):
        self._p = panel
        self.t = t
        self.date = panel.dates[t]
        self._universe: list[str] | None = None

    def _chk(self, i: int) -> None:
        if i > self.t:
            raise LookAheadError(f"index {i} > t={self.t}")

    def close(self, sym: str, lag: int = 0) -> float | None:
        i = self.t - lag
        self._chk(i)
        b = self._p.bar(sym, i)
        return b.close if b and b.good else None

    def closes(self, sym: str, n: int) -> list[float] | None:
        """Last n good closes ending at t (None if any is missing)."""
        out = []
        for lag in range(n - 1, -1, -1):
            c = self.close(sym, lag)
            if c is None:
                return None
            out.append(c)
        return out

    def ret(self, sym: str, lookback: int) -> float | None:
        a, b = self.close(sym, lookback), self.close(sym)
        return None if a is None or b is None else b / a - 1

    def adv(self, sym: str) -> float:
        return self._p.adv(sym, self.t)

    def universe(self, top_n: int = 30) -> list[str]:
        if self._universe is None:
            self._universe = self._p.universe(self.t, top_n)
        return self._universe

    def funding_z(self, sym: str) -> float | None:
        """E1 funding-crowding z at close t (prints strictly before the close); None if unknown."""
        z = self._p.funding_z.get(sym)
        return z[self.t] if z is not None else None

    def funding_mean(self, sym: str, L: int) -> float | None:
        """H12: mean daily funding over the L days ending at close t; None if unknown."""
        m = self._p.funding_mean.get(L, {}).get(sym)
        return m[self.t] if m is not None else None

    def oi(self, sym: str) -> dict | None:
        """E2 open-interest features at close t; None if unknown."""
        f = self._p.oi_feat.get(sym)
        return f[self.t] if f is not None else None

    def taker_z(self, sym: str, lookback_days: int) -> float | None:
        """E3 taker-buy share z at close t; None if unknown."""
        z = self._p.taker_z.get(lookback_days, {}).get(sym)
        return z[self.t] if z is not None else None

    def listed_days(self, sym: str) -> int:
        """Days since the pair's first bar in the archive, counted at t (listing-age proxy, H4)."""
        return self._p.history_len(sym, self.t)

    def good(self, sym: str) -> bool:
        b = self._p.bar(sym, self.t)
        return bool(b and b.good)

"""QA: listing/delisting dates, gaps, timestamp continuity, execution timing, delisting losses.

Reads only data/bars_1d (checksummed source). Prints a JSON report; writes reports/qa/data_audit.json.
Usage: python3 scripts/qa_data_audit.py
"""

import datetime as dt
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sharpstack.market import Panel  # noqa: E402

p = Panel.load()
D = lambda s: dt.date.fromisoformat(s)  # noqa: E731
last_day = p.dates[-1]
rep = {"panel": {"first": p.dates[0], "last": last_day, "symbols": len(p.symbols),
                 "dropped_incomplete_trailing_days": p.dropped_incomplete,
                 "bar_quality_failures": p.quality_failures}}

# calendar gaps in the global date index (whole days with no symbol at all)
gaps = [(a, b) for a, b in zip(p.dates, p.dates[1:]) if (D(b) - D(a)).days != 1]
rep["calendar_gaps"] = gaps

# per-symbol internal gaps and delistings
internal, delisted, ever_universe = {}, [], set()
for i in range(0, len(p.dates), 7):
    ever_universe.update(p.universe(i))
for s in p.symbols:
    arr = p.bars[s]
    f, l_ = p.first[s], p.last[s]
    missing = sum(1 for i in range(f, l_ + 1) if arr[i] is None)
    if missing:
        internal[s] = missing
    if l_ < len(p.dates) - 1:
        delisted.append(s)
rep["symbols_with_internal_missing_days"] = {"count": len(internal), "total_missing_days": sum(internal.values()),
                                             "worst": sorted(internal.items(), key=lambda kv: -kv[1])[:10]}
rep["delisted"] = {"count": len(delisted), "by_year": {}}
for s in delisted:
    y = p.dates[p.last[s]][:4]
    rep["delisted"]["by_year"][y] = rep["delisted"]["by_year"].get(y, 0) + 1
# delisted names that were ever in the tradable universe, and their last-30-day price path
du = sorted(set(delisted) & ever_universe)
paths = []
for s in du:
    l_ = p.last[s]
    c_end = p.bars[s][l_].close
    c_30 = next((p.bars[s][i].close for i in range(l_ - 30, l_) if p.bars[s][i]), None)
    paths.append({"symbol": s, "last_bar": p.dates[l_], "ret_last_30d": c_end / c_30 - 1 if c_30 else None,
                  "adv_at_end_usd": round(p.adv(s, l_))})
rep["delisted_that_were_ever_in_universe"] = {"count": len(du), "items": paths}

# timestamp unit switch (Binance moved spot timestamps to microseconds in 2025): continuity check
btc = [d for d in p.dates if "2024-12-25" <= d <= "2025-01-07" and p.bars["BTCUSDT"][p.index[d]]]
rep["ms_to_us_switch_btc_days_present"] = btc

# execution timing: next open vs previous close for universe members (24/7 market => should be ~0)
devs = []
for i in range(p.index.get("2019-01-01", 0), len(p.dates) - 1, 7):
    for s in p.universe(i):
        a, b = p.bars[s][i], p.bars[s][i + 1]
        if a and b:
            devs.append(abs(b.open / a.close - 1))
devs.sort()
q = lambda x: devs[min(len(devs) - 1, int(x * len(devs)))]  # noqa: E731
rep["next_open_vs_close_abs_gap"] = {"n": len(devs), "median": q(0.5), "p99": q(0.99), "max": devs[-1],
                                     "share_over_1pct": sum(1 for d in devs if d > 0.01) / len(devs)}

# first bars after listing: excluded by min_history?
rep["listing_rule"] = f"a symbol enters the universe only after {p.min_history} good daily bars"

out = ROOT / "reports" / "qa"
out.mkdir(parents=True, exist_ok=True)
(out / "data_audit.json").write_text(json.dumps(rep, indent=1, default=str))
summary = {k: v for k, v in rep.items() if k not in ("delisted_that_were_ever_in_universe",)}
summary["delisted_in_universe_count"] = len(du)
rets = [x["ret_last_30d"] for x in paths if x["ret_last_30d"] is not None]
if rets:
    rets.sort()
    summary["delisted_in_universe_last30d_return_median"] = rets[len(rets) // 2]
    summary["delisted_in_universe_last30d_return_p10"] = rets[len(rets) // 10]
print(json.dumps(summary, indent=1, default=str))

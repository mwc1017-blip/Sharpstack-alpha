"""Pre-registered secondary checks, run after research:
- E3 (taker_flow_h1): the selected configuration re-run with fills at 02:00 UTC (one more hour of
  delay; registered failure criterion), over the OOS window, same costs.
- H4 (listing_ew): random-drop null (gross, daily, as E1's EW null) and the number of distinct
  pairs excluded over the OOS window (rejection if under 20).
Writes reports/e3h4_checks.json."""

import json
import math
import random
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sharpstack import altdata, funding  # noqa: E402
from sharpstack.costs import CostModel  # noqa: E402
from sharpstack.engine import Portfolio, RiskLimits  # noqa: E402
from sharpstack.market import Panel  # noqa: E402
from sharpstack.research import GATES, _folds  # noqa: E402
from sharpstack.strategies import research_grid  # noqa: E402


def sharpe(x):
    m = sum(x) / len(x)
    sd = math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))
    return m / sd * math.sqrt(365) if sd > 0 else 0.0


def main():
    p = Panel.load()
    funding.attach(p, funding.load())
    altdata.attach(p, altdata.load_oi(), altdata.load_taker())
    altdata.attach_hourly(p, altdata.load_hourly())
    oos_from, oos_to = _folds(p.dates)[0][1], GATES["holdout_start"]
    rep = json.loads(Path("reports/research.json").read_text())
    out = {"window": [oos_from, oos_to]}
    i0 = p.index[oos_from] - 1
    i1 = p.index[next(d for d in p.dates if d >= oos_to)] - 1
    pick = rep["families"]["taker_flow_h1"]["holdout_pick"]
    s1 = next(s for s in research_grid() if s.id == pick)
    res = {}
    for h in (1, 2):
        s = replace(s1, fill_hour=h)
        r = Portfolio(p, s, CostModel(), RiskLimits(kill_dd=None), record_events=False).run(i0, i1)
        res[f"{h:02d}:00"] = {"sharpe": sharpe(r.returns), "total_return": r.equity[-1] / r.equity[0] - 1,
                             "orders_failed": r.counts["orders_failed"]}
    out["e3_delay"] = {"pick": pick, **res}

    rng = random.Random(20261208)
    pick4 = rep["families"]["listing_ew"]["holdout_pick"]
    n_ex = next(s for s in research_grid() if s.id == pick4).params["exclude_days"]
    idx = [i for i, d in enumerate(p.dates) if oos_from <= d < oos_to and i > 0]
    strat, bench, excluded = [], [], set()
    nulls = [[] for _ in range(200)]
    for i in idx:
        u = p.universe(i - 1)
        rets = {}
        for s in u:
            a, b = p.bar(s, i - 1), p.bar(s, i)
            rets[s] = b.close / a.close - 1 if a and b and a.good and b.good else 0.0
        ex = [s for s in u if p.history_len(s, i - 1) <= n_ex]
        excluded |= set(ex)
        strat.append(sum(v for s, v in rets.items() if s not in ex) / len(u))
        bench.append(sum(rets.values()) / len(u))
        for nl in nulls:
            drop = set(rng.sample(u, len(ex))) if ex else set()
            nl.append(sum(v for s, v in rets.items() if s not in drop) / len(u))
    sr = sharpe(strat)
    ns = [sharpe(n) for n in nulls]
    out["h4"] = {"pick": pick4, "gross_sharpe": sr, "bench_gross_sharpe": sharpe(bench),
                 "random_drop_p": sum(1 for n in ns if n >= sr) / len(ns),
                 "distinct_pairs_excluded": len(excluded),
                 "total_gross_excess": sum(a - b for a, b in zip(strat, bench))}
    Path("reports/e3h4_checks.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()

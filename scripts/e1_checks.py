"""E1 pre-registered secondary checks (docs/PHASE2.md, E1 addendum): random-timing null and
episode concentration. Gross returns, no costs, OOS window only. Writes reports/e1_checks.json."""

import json
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sharpstack import funding  # noqa: E402
from sharpstack.market import Panel  # noqa: E402
from sharpstack.research import GATES, _folds  # noqa: E402

SEED, REPS_BTC, REPS_EW = 20261208, 1000, 200


def sharpe(x):
    m = sum(x) / len(x)
    sd = math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))
    return m / sd * math.sqrt(365) if sd > 0 else 0.0


def episodes(active, excess):
    eps, cur = [], None
    for a, e in zip(active, excess):
        if a:
            cur = (cur or 0.0) + e
        elif cur is not None:
            eps.append(cur)
            cur = None
    if cur is not None:
        eps.append(cur)
    total = sum(excess)
    top4 = sum(sorted(eps, reverse=True)[:4])
    return {"episodes": len(eps), "total_gross_excess": total, "top4_sum": top4,
            "fails": (total <= 0) or (top4 >= total)}


def main():
    p = Panel.load()
    funding.attach(p, funding.load())
    oos_from, oos_to = _folds(p.dates)[0][1], GATES["holdout_start"]
    idx = [i for i, d in enumerate(p.dates) if oos_from <= d < oos_to and i > 0]
    rng = random.Random(SEED)
    out = {"window": [oos_from, oos_to], "seed": SEED, "btc": {}, "ew": {}}

    def r(sym, i):
        a, b = p.bar(sym, i - 1), p.bar(sym, i)
        return b.close / a.close - 1 if a and b and a.good and b.good else 0.0

    btc = [r("BTCUSDT", i) for i in idx]
    z = p.funding_z["BTCUSDT"]
    for thr in (1.0, 1.5, 2.0):
        mask = [0 if (z[i - 1] is not None and z[i - 1] >= thr) else 1 for i in idx]  # held at close i-1
        strat = [m * x for m, x in zip(mask, btc)]
        sr = sharpe(strat)
        null = []
        for _ in range(REPS_BTC):
            k = rng.randrange(1, len(mask))
            sh = mask[k:] + mask[:k]
            null.append(sharpe([m * x for m, x in zip(sh, btc)]))
        out["btc"][str(thr)] = {"gross_sharpe": sr, "days_out": len(mask) - sum(mask),
                                "random_timing_p": sum(1 for n in null if n >= sr) / len(null),
                                **episodes([m == 0 for m in mask], [s - b for s, b in zip(strat, btc)])}
    for thr in (1.0, 1.5, 2.0):
        strat, bench, drops, null_runs = [], [], [], [[] for _ in range(REPS_EW)]
        for i in idx:
            u = p.universe(i - 1)
            if not u:
                strat.append(0.0); bench.append(0.0); drops.append(0)
                for n in null_runs:
                    n.append(0.0)
                continue
            rets = {s: r(s, i) for s in u}
            zz = {s: (p.funding_z.get(s) or [None] * len(p.dates))[i - 1] for s in u}
            keep = [s for s in u if not (zz[s] is not None and zz[s] >= thr)]
            strat.append(sum(rets[s] for s in keep) / len(u))
            bench.append(sum(rets.values()) / len(u))
            nd = len(u) - len(keep)
            drops.append(nd)
            for n in null_runs:
                dropped = set(rng.sample(u, nd)) if nd else set()
                n.append(sum(v for s, v in rets.items() if s not in dropped) / len(u))
        sr = sharpe(strat)
        nulls = [sharpe(n) for n in null_runs]
        out["ew"][str(thr)] = {"gross_sharpe": sr, "bench_gross_sharpe": sharpe(bench),
                               "avg_dropped": sum(drops) / len(drops),
                               "random_drop_p": sum(1 for n in nulls if n >= sr) / len(nulls),
                               **episodes([d > 0 for d in drops], [s - b for s, b in zip(strat, bench)])}
    Path("reports/e1_checks.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()

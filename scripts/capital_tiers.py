"""Capital-tier feasibility: the same strategy order flow at $100 ... $10,000 under several venue
cost structures. Deterministic; every number comes from the engine on checksummed data.

Scenarios (fees are per side; the spread/impact/latency part is costs.py's model, scaled to the tier):
  internal      costs.py as in research (10 bps fee, no minimum)
  alpaca_crypto 25 bps taker (Alpaca crypto tier 1), $5 minimum order (BTC/USD min 0.0001 BTC = $4.55 at
                the 2026-12-04 close; Alpaca support table, Nov 2022)
  retail_60     60 bps fee, $1 minimum (ASSUMPTION for a high-fee retail tier; Coinbase's schedule
                needs sign-in and was not checked)
  dex_fixed     50 bps (Jupiter quote haircut, estimate) + $0.25 fixed per fill (ESTIMATE for network,
                priority fee and occasional account rent). Cost-structure sensitivity only: the
                Binance universe is not all on Solana.
  stress_2x / stress_3x  internal model with every cost component multiplied
Window 2020-01-01 .. latest bar (OOS + holdout), each family's holdout pick from reports/research.json.
"""

import json
import math
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sharpstack import altdata, funding  # noqa: E402
from sharpstack.costs import CostModel  # noqa: E402
from sharpstack.engine import Portfolio, RiskLimits  # noqa: E402
from sharpstack.market import Panel  # noqa: E402
from sharpstack.strategies import benchmarks, research_grid  # noqa: E402

TIERS = [100, 250, 500, 1000, 2500, 5000, 10000]
SCEN = {
    "zero_cost": CostModel(cost_mult=0.0),   # gross reference: cost drag = CAGR(zero_cost) - CAGR(scenario)
    "internal": CostModel(),
    "alpaca_crypto": CostModel(fee_bps=25.0, min_order_usd=5.0),
    "retail_60": CostModel(fee_bps=60.0, min_order_usd=1.0),
    "dex_fixed": CostModel(fee_bps=50.0, fixed_usd=0.25),
    "stress_2x": CostModel(cost_mult=2.0),
    "stress_3x": CostModel(cost_mult=3.0),
}
START = "2020-01-01"
_P = None


def _init():
    global _P
    _P = Panel.load()
    funding.attach(_P, funding.load())
    altdata.attach(_P, altdata.load_oi(), altdata.load_taker())
    altdata.attach_hourly(_P, altdata.load_hourly())   # taker_flow_h1 fills at 01:00 (was missing)


def _strats():
    r = json.loads(Path("reports/research.json").read_text())
    picks = {f["holdout_pick"] for f in r["families"].values()}
    out = {s.id: s for s in research_grid() if s.id in picks}
    out.update({b.id: b for b in benchmarks() if b.family != "bench_cash"})
    return out


def job(args):
    sid, scen, tier = args
    s = _strats()[sid]
    i0 = _P.index[next(d for d in _P.dates if d >= START)] - 1
    i1 = len(_P.dates) - 1
    pf = Portfolio(_P, s, SCEN[scen], RiskLimits(kill_dd=None), capital=float(tier), record_events=False)
    res = pf.run(i0, i1)
    eq = res.equity
    rets = res.returns
    yrs = (len(eq) - 1) / 365
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1))
    peak, dd = eq[0], 0.0
    for e in eq:
        peak = max(peak, e)
        dd = max(dd, 1 - e / peak)
    hold = [e for d, e in zip(res.dates, eq) if d >= "2025-12-01"]
    c = res.counts
    return {"strategy": sid, "scenario": scen, "tier": tier, "final": round(eq[-1], 2),
            "cagr": round((eq[-1] / eq[0]) ** (1 / yrs) - 1, 4) if eq[-1] > 0 else -1.0,
            "sharpe": round(m / sd * math.sqrt(365), 3) if sd > 0 else 0.0, "max_dd": round(dd, 4),
            "holdout_return": round(hold[-1] / hold[0] - 1, 4) if hold else None,
            "fills": c["fills"], "orders_below_min": c["orders_below_min"],
            "costs_paid": round(c.get("costs_paid", 0.0), 2),
            "costs_pct_initial_per_year": round(c.get("costs_paid", 0.0) / tier / yrs, 4)}


def main():
    _init()
    ids = sorted(_strats())
    jobs = [(sid, sc, t) for sid in ids for sc in SCEN for t in TIERS]
    with Pool(4, initializer=_init) as pool:
        rows = pool.map(job, jobs)
    Path("reports/capital").mkdir(parents=True, exist_ok=True)
    Path("reports/capital/tiers.json").write_text(json.dumps({"start": START, "rows": rows}, indent=1))
    # Viability summary: annual cost drag (CAGR points) by tier, and the smallest tier whose drag is
    # within 1 point of the $10k drag with no order lost to a venue minimum.
    by = {(r["strategy"], r["scenario"], r["tier"]): r for r in rows}
    summary = []
    for sid in ids:
        for sc in SCEN:
            if sc == "zero_cost":
                continue
            drag = {t: round(by[(sid, "zero_cost", t)]["cagr"] - by[(sid, sc, t)]["cagr"], 4) for t in TIERS}
            ok = [t for t in TIERS if drag[t] <= drag[TIERS[-1]] + 0.01 and by[(sid, sc, t)]["orders_below_min"] == 0
                  and by[(sid, sc, t)]["final"] > 0]
            summary.append({"strategy": sid, "scenario": sc, "drag_by_tier": drag,
                            "lost_orders_by_tier": {t: by[(sid, sc, t)]["orders_below_min"] for t in TIERS},
                            "smallest_viable_tier": min(ok) if ok else None})
    Path("reports/capital/tiers_summary.json").write_text(json.dumps(summary, indent=1))
    for r in summary:
        print(json.dumps(r))


if __name__ == "__main__":
    main()

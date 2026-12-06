"""QA: stress-test costs, spreads, slippage/impact, execution delay and delisting haircuts.

The walk-forward picks of the research run are held fixed; only the execution assumptions
change. Prints OOS Sharpe / CAGR / max DD per family and scenario.
Writes reports/qa/stress.json. Usage: python3 scripts/qa_stress.py
"""

import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sharpstack import stats  # noqa: E402
from sharpstack.costs import CostModel  # noqa: E402
from sharpstack.engine import Portfolio, RiskLimits  # noqa: E402
from sharpstack.market import Panel  # noqa: E402
from sharpstack.research import GATES, _window  # noqa: E402
from sharpstack.strategies import research_grid  # noqa: E402

R = json.loads((ROOT / "reports" / "research.json").read_text())
p = Panel.load()
i0 = p.index[GATES["research_start"]] - 1
i1 = len(p.dates) - 1
grid = {s.id: s for s in research_grid()}

SCEN = {
    "base": {},
    "costs_x0.5": {"cost": {"cost_mult": 0.5}},
    "costs_x2": {"cost": {"cost_mult": 2.0}},
    "costs_x3": {"cost": {"cost_mult": 3.0}},
    "spread_x3": {"cost": {"spread_mult": 3.0}},
    "impact_y3": {"cost": {"impact_y": 3.0}},
    "fee_25bps": {"cost": {"fee_bps": 25.0}},
    "delay_1d": {"delay": 1},
    "delist_haircut_50": {"lim": {"delist_haircut": 0.5}},
    "delist_haircut_100": {"lim": {"delist_haircut": 0.999}},
    "all_x2_delay_1d_haircut_50": {"cost": {"cost_mult": 2.0}, "delay": 1, "lim": {"delist_haircut": 0.5}},
}


def run(sid, sc):
    s = grid[sid]
    s = type(s)(params=s.params, rebalance_every=s.rebalance_every)
    lim = replace(RiskLimits(kill_dd=None), **sc.get("lim", {}))
    pf = Portfolio(p, s, replace(CostModel(), **sc.get("cost", {})), lim, record_events=False,
                   exec_delay=sc.get("delay", 0))
    res = pf.run(i0, i1)
    return dict(zip(res.dates[1:], res.returns))


out = {}
for fam, f in sorted(R["families"].items()):
    out[fam] = {}
    for name, sc in SCEN.items():
        cache, stitched, prev = {}, [], None
        for pk in f["picks"]:
            if pk["strategy"] not in cache:
                cache[pk["strategy"]] = run(pk["strategy"], sc)
            seg = _window(cache[pk["strategy"]], pk["test_from"], pk["test_to"])
            if prev is not None and prev != pk["strategy"] and seg:
                seg[0] -= GATES["switch_cost"] * sc.get("cost", {}).get("cost_mult", 1.0)
            stitched += seg
            prev = pk["strategy"]
        out[fam][name] = {"sharpe": stats.sharpe(stitched), "cagr": stats.cagr(stitched),
                          "max_dd": stats.max_drawdown(stitched)}
(ROOT / "reports" / "qa").mkdir(parents=True, exist_ok=True)
(ROOT / "reports" / "qa" / "stress.json").write_text(json.dumps(out, indent=1))
print(f"{'scenario':28s}" + "".join(f"{f:>22s}" for f in out))
for name in SCEN:
    print(f"{name:28s}" + "".join(f"  SR {out[f][name]['sharpe']:5.2f} CAGR {out[f][name]['cagr']*100:5.0f}%" for f in out))

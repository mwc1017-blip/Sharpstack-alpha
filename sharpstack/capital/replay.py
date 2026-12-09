"""Historical replay of a frozen strategy through the simulated capital layer.

Uses the same panel, strategy code and cost model as research. Decisions at day i's close,
fills at day i+1's open, costs from the cost model at that size. A replay is a rehearsal of the
capital machinery (sizing, limits, halts, reconciliation, accounting, tax export) at a small
account size; it is not new evidence of edge and it runs with mode="replay" (no approval needed
because no account is operated). Writes ledger, tax lots and transactions to the output folder.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..costs import CostModel
from ..market import Panel
from ..strategies import benchmarks, research_grid
from .account import CapitalAccount
from .broker import make_broker
from .limits import LIMITS_PATH, Limits


def run(strategy_id: str, start: str, out: Path, deposit: float = 1000.0, limits_path: Path = LIMITS_PATH,
        panel: Panel | None = None) -> dict:
    strat = next((s for s in research_grid() + benchmarks() if s.id == strategy_id), None)
    if strat is None:
        raise KeyError(f"unknown strategy id {strategy_id}")
    lim = Limits.from_dict(json.loads(Path(limits_path).read_text()))
    panel = panel or Panel.load()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    led = out / "capital.jsonl"
    if led.exists():
        led.unlink()                       # a replay output is regenerated, never appended to
    acct = CapitalAccount(lim, make_broker(lim.environment, 0.0), led, out / "state", approval=None, mode="replay")
    costs = CostModel()
    i0 = panel.index[next(d for d in panel.dates if d >= start)]
    acct.deposit(deposit, panel.dates[i0] + "T00:00:00Z")
    state: dict = {}
    steps = []
    for i in range(i0, len(panel.dates) - 1):
        v = panel.view(i)
        held = acct.book.positions()
        closes = {s: panel.bar(s, i).close for s in set(panel.symbols) if panel.bar(s, i)}
        eq = acct.book.equity({s: closes.get(s, 0.0) for s in held}) or 1.0
        weights = {s: q * closes.get(s, 0.0) / eq for s, q in held.items()}
        raw = strat.targets(v, weights, state)
        if raw is None:                    # not a rebalance day: hold current weights
            raw = weights
        nxt = {s: panel.bar(s, i + 1).open for s in set(raw) | set(held) if panel.bar(s, i + 1)}
        ref = {s: closes[s] for s in set(raw) | set(held) if s in closes}
        bps = {s: costs.per_side_bps(max(w, 0) * eq, panel.adv(s, i), panel.vol(s, i)) for s, w in raw.items()}
        bps.update({s: costs.per_side_bps(weights.get(s, 0) * eq, panel.adv(s, i), panel.vol(s, i))
                    for s in held if s not in bps})
        steps.append(acct.step(panel.dates[i] + "T23:59:59Z", raw, ref, nxt, bps))
    tax = acct.book.export(out)
    last = steps[-1] if steps else {}
    summary = {"strategy": strategy_id, "from": panel.dates[i0], "to": panel.dates[-2], "deposit": deposit,
               "final_equity": last.get("equity"), "realized": last.get("realized"),
               "unrealized": last.get("unrealized"), "fills": sum(s.get("fills", 0) for s in steps),
               "halted": acct.halted, "reconciliation_breaks": sum(1 for s in steps if s.get("reconciled") is False),
               "tax": tax}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary

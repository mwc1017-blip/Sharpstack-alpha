"""Forward paper trading.

`init` freezes one configuration per family (the research holdout pick) plus the
benchmarks into paper/config.json with a freeze timestamp. The first decision is
taken at the close of the first full UTC day after the freeze, the first fill at
the next open, so no paper fill can be priced from a bar that closed before the
configuration was frozen.

`step` replays the frozen configurations deterministically from the start date to
the newest verified bar using the same engine as the backtests (kill switch ON),
then appends to ledger/paper.jsonl only the events dated after the last recorded
day. It also re-derives the already-recorded days and checks their digest against
the ledger: if the source data changed retroactively, the step refuses
(`replay_mismatch`) instead of silently rewriting history.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

from .costs import CostModel
from .engine import Portfolio, RiskLimits
from .ledger import Ledger
from .market import Panel
from .strategies import benchmarks, build

ROOT = Path(__file__).resolve().parent.parent
CONF = ROOT / "paper" / "config.json"
LEDGER = ROOT / "ledger" / "paper.jsonl"
GATES = json.loads((ROOT / "config" / "gates.json").read_text())


def _digest(events: list[dict]) -> str:
    return hashlib.sha256(json.dumps(events, sort_keys=True, default=str).encode()).hexdigest()


def init(now: dt.datetime | None = None) -> dict:
    if CONF.exists():
        raise SystemExit("paper/config.json exists: configurations are frozen. Start a new paper book instead.")
    now = now or dt.datetime.now(dt.UTC)
    report = json.loads((ROOT / "reports" / "research.json").read_text())
    strategies = []
    for fam, f in sorted(report["families"].items()):
        fam_name, params = _parse_id(f["holdout_pick"])
        strategies.append({"family": fam_name, "params": params, "research_verdict": f["verdict"],
                           "research_reasons": f["reasons"]})
    for b in benchmarks():
        strategies.append({"family": b.family, "params": b.params, "research_verdict": "benchmark",
                           "research_reasons": []})
    # the close of the freeze day happens after the freeze; its fill is at the next open
    start = now.date().isoformat()
    conf = {"frozen_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "first_decision_close": start,
            "research_run_id": report["run_id"], "capital_usd": GATES["capital_paper_usd"],
            "risk_limits": GATES["risk_limits_paper"], "strategies": strategies}
    conf["config_sha256"] = hashlib.sha256(json.dumps(conf, sort_keys=True).encode()).hexdigest()
    CONF.parent.mkdir(exist_ok=True)
    CONF.write_text(json.dumps(conf, indent=1))
    Ledger(LEDGER).append("paper_book_frozen", conf)
    return conf


def _parse_id(sid: str) -> tuple[str, dict]:
    fam, rest = sid.split("(", 1)
    params = {}
    for kv in rest.rstrip(")").split(","):
        if not kv:
            continue
        k, v = kv.split("=")
        params[k] = {"True": True, "False": False}.get(v, None)
        if params[k] is None:
            params[k] = float(v) if "." in v else int(v)
    return fam, params


def step(panel: Panel | None = None) -> dict:
    conf = json.loads(CONF.read_text())
    ledger = Ledger(LEDGER)
    panel = panel or Panel.load()
    latest = panel.dates[-1]
    start = conf["first_decision_close"]
    out = {"latest_bar": latest, "first_decision_close": start, "strategies": {}}
    if start not in panel.index:
        out["status"] = "awaiting_first_bar"
        ledger.append("paper_step", {"latest_bar": latest, "status": out["status"]})
        (ROOT / "reports" / "paper.json").write_text(json.dumps(out, indent=1))
        return out
    recorded: dict[str, str] = {}   # strategy -> last recorded date
    digests: dict[str, dict] = {}   # strategy -> {date: digest}
    for rec in ledger.records():
        if rec["kind"] == "paper_day":
            p = rec["payload"]
            recorded[p["strategy"]] = max(recorded.get(p["strategy"], ""), p["date"])
            digests.setdefault(p["strategy"], {})[p["date"]] = p["events_sha256"]
    lim = RiskLimits(**{k: v for k, v in conf["risk_limits"].items()})
    for sc in conf["strategies"]:
        strat = build(sc["family"], sc["params"])
        pf = Portfolio(panel, strat, CostModel(), lim, capital=conf["capital_usd"])
        res = pf.run(panel.index[start], len(panel.dates) - 1)
        by_day: dict[str, list] = {}
        for e in res.events:
            by_day.setdefault(e["date"], []).append(e)
        last = recorded.get(strat.id, "")
        for d, eq, ex in zip(res.dates, res.equity, res.exposure):
            evs = by_day.get(d, [])
            dg = _digest(evs)
            if d <= last:
                if digests[strat.id].get(d) != dg:
                    raise SystemExit(f"replay_mismatch for {strat.id} on {d}: source data changed")
                continue
            for e in evs:
                ledger.append(e["kind"], e)
            ledger.append("paper_day", {"strategy": strat.id, "date": d, "equity": round(eq, 2),
                                        "exposure": round(ex, 4), "events_sha256": dg})
        unreal = sum(q * pf.last_px[s] for s, q in pf.qty.items()) - sum(pf.cost_basis.values())
        out["strategies"][strat.id] = {
            "family": sc["family"], "research_verdict": sc["research_verdict"],
            "dates": res.dates, "equity": res.equity, "exposure": res.exposure,
            "realized_pnl": res.counts["realized_pnl"], "unrealized_pnl": unreal,
            "costs_paid": res.counts["costs_paid"], "positions": res.final_positions,
            "trades": res.trades[-50:], "counts": res.counts, "halted_on": res.halted_on,
            "pending_orders": pf.pending,
        }
    out["status"] = "ok"
    (ROOT / "reports" / "paper.json").write_text(json.dumps(out, indent=1, default=float))
    return out

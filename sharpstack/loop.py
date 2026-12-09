"""Autonomous research loop: the deterministic part that needs no Claude session.

Each run (python -m sharpstack loop):
  1. Screen every registered hypothesis for readiness (screen.py).
  2. Run each data-gated analysis whose recording threshold is reached, with its pre-registered
     failure rule (today: E4 first look at 90 days, unscreened set; decision at 180).
  3. Write the next-task queue (reports/research_queue.md) ordered: analyses due > testable now >
     build needed > recording. Tasks that need judgement or new code are marked NEEDS_CLAUDE.
  4. Append a loop_run record to ledger/research.jsonl (hash-chained).
It never edits the hypothesis registry or the strategy grid (registering trials stays a reviewed
commit), never changes a gate, and never produces a buy/sell call.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
from pathlib import Path

from .collect.sources import SHADOW_USD, e4_outcomes
from .collect.store import Store, datasets_root
from .ledger import Ledger
from .screen import screen, to_markdown

ROOT = Path(__file__).resolve().parent.parent
E4_COST = 0.01 + 2 * 0.05 / SHADOW_USD   # pre-registered 1% (fees, priority, MEV) + $0.05 per tx each way
E4_FIRST_LOOK_DAYS, E4_DECISION_DAYS = 90, 180


def bootstrap_mean_ci(xs: list[float], reps: int = 2000, seed: int = 20261208) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(xs)
    means = sorted(sum(xs[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    return means[int(0.025 * reps)], means[int(0.975 * reps) - 1]


def e4_analysis(store: Store, now: dt.datetime, days_recorded: int) -> dict:
    out = e4_outcomes(store.first_seen(), store.read_state("e4_entries.jsonl"),
                      store.read_state("e4_exits.jsonl"), now)
    res = {"days_recorded": days_recorded, "stage": "recording", "horizons": {}}
    for h, o in out.items():
        net = [r - E4_COST for r in o["returns"]]
        row = {k: v for k, v in o.items() if k != "returns"}
        row["n_closed"] = len(net)
        if len(net) >= 30:
            lo, hi = bootstrap_mean_ci(net)
            row.update(mean_net=sum(net) / len(net), ci95=[lo, hi],
                       total_loss_share=sum(1 for r in o["returns"] if r <= -0.999) / len(net))
        res["horizons"][str(h)] = row
    if days_recorded >= E4_FIRST_LOOK_DAYS:
        res["stage"] = "decision" if days_recorded >= E4_DECISION_DAYS else "first_look"
        fails = [h for h, r in res["horizons"].items() if "ci95" in r and r["ci95"][1] <= 0]
        res["unscreened_failure_horizons"] = fails  # upper bound <= 0: the raw set loses money with 95% confidence
    return res


def run(datasets: Path | None = None, now: dt.datetime | None = None, write: bool = True) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    ds = datasets or datasets_root()
    s = screen(ROOT / "config" / "venues.json", ROOT / "research" / "hypotheses.json", ds if ds.is_dir() else None)
    rows = {r["id"]: r for r in s["rows"]}
    tasks = []
    analyses = {}
    e4 = rows.get("H6-solana-new-token-screen")
    if e4 and ds.is_dir():
        analyses["E4"] = e4_analysis(Store(ds), now, e4["days_recorded"])
        if analyses["E4"]["stage"] != "recording":
            tasks.append(("analysis_due", "H6-solana-new-token-screen",
                          f"E4 {analyses['E4']['stage']}: results in reports/research_loop.json. NEEDS_CLAUDE: join the "
                          "safety snapshots to apply the 8 pre-registered screens before the decision."))
    for r in s["rows"]:
        if r["tier"] == "testable_now":
            tasks.append(("testable_now", r["id"], f"{r['why']}: run `python -m sharpstack research`"))
        elif r["tier"] == "build_needed":
            tasks.append(("build_needed", r["id"], f"NEEDS_CLAUDE: {r['why']}"))
        elif r["tier"] == "recording":
            tasks.append(("recording", r["id"], r["why"]))
    if not any(t[0] in ("analysis_due", "testable_now") for t in tasks):
        tasks.insert(0, ("propose", "-", "No hypothesis is testable now. NEEDS_CLAUDE: researcher agent proposes "
                                         "new pre-registered hypotheses (docs/DISCOVERY_ROADMAP.md rules)."))
    order = {"propose": 0, "analysis_due": 1, "testable_now": 2, "build_needed": 3, "recording": 4}
    tasks.sort(key=lambda t: order[t[0]])
    result = {"at": now.isoformat(timespec="seconds"), "tasks": [list(t) for t in tasks], "analyses": analyses}
    if write:
        md = ["# Research queue", "", f"Generated {result['at']} by `python -m sharpstack loop` (no Claude session).", "",
              "| # | Kind | Hypothesis | Task |", "|---|---|---|---|"]
        md += [f"| {i} | {k} | {h} | {t} |" for i, (k, h, t) in enumerate(tasks, 1)]
        (ROOT / "reports" / "research_queue.md").write_text("\n".join(md) + "\n\n" + to_markdown(s))
        (ROOT / "reports" / "research_loop.json").write_text(json.dumps(result, indent=1, default=str))
        led = Ledger(ROOT / "ledger" / "research.jsonl")
        last = next((r for r in reversed(led.records()) if r["kind"] == "run_finished"), None)
        rep = ROOT / "reports" / "research.json"
        rep_sha = hashlib.sha256(rep.read_bytes()).hexdigest() if rep.exists() else None
        led.append("loop_run", {
            "at": result["at"], "tasks": len(tasks),
            # Binds this loop to the research run whose report it read (research_task_preflight.py).
            "research_run_id": last["payload"]["run_id"] if last else None,
            "research_finished_seq": last["seq"] if last else None,
            "report_sha256": rep_sha,
            "next": tasks[0][:2] if tasks else None,
            "e4_stage": analyses.get("E4", {}).get("stage")})
    return result

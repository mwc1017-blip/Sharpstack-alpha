"""Opportunity screen: which hypothesis, in which market, can be tested next, and on what.

Deterministic and offline. It reads three files and (optionally) the forward-dataset tree:
  config/venues.json        venues, markets, and how each hypothesis maps to them
  research/hypotheses.json  registry: status, grid size (trials)
  <datasets>/<source>/YYYY/MM/DD/*.jsonl.gz   days actually recorded per forward dataset

It ranks readiness, not expected profit: the screen never says a market is attractive, only
what stands between a hypothesis and its next gate. No P/L numbers come from here.
"""

from __future__ import annotations

import json
from pathlib import Path

TIERS = [
    ("testable_now", "Data free and in hand, grid pre-registered: can run through gates v2.1 now"),
    ("build_needed", "Data free and retrievable, but code or a grid is missing"),
    ("recording", "Needs forward data that cannot be downloaded later; collector built"),
    ("not_started", "No collector and no grid"),
    ("rejected", "Failed its gates; kept for the record"),
]


def recorded_days(datasets: Path | None, source: str | None) -> int:
    if not datasets or not source:
        return 0
    root = datasets / source
    if not root.is_dir():
        return 0
    return len({p.parent for p in root.glob("*/*/*/*.jsonl.gz")})


def classify(hid: str, h: dict, m: dict, days: int) -> tuple[str, str]:
    if h.get("status") == "rejected":
        return "rejected", h.get("result", "rejected")
    if not m:
        return "not_started", "not mapped to a market"
    need = m.get("forward_days_needed")
    if m.get("retro"):
        if m.get("blocker") or not h.get("trials"):
            return "build_needed", m.get("blocker") or "no pre-registered grid"
        return "testable_now", f"{h['trials']} trials pre-registered"
    if need:
        left = max(need - days, 0)
        return "recording", f"{days} of {need} days recorded ({left} to first look)"
    return "not_started", m.get("blocker") or "no data route"


def screen(venues_path: Path, hyp_path: Path, datasets: Path | None = None) -> dict:
    v = json.loads(venues_path.read_text())
    hyps = json.loads(hyp_path.read_text())["hypotheses"]
    rows = []
    for h in hyps:
        hid = h["id"]
        m = v["hypothesis_markets"].get(hid, {})
        days = recorded_days(datasets, m.get("dataset"))
        tier, why = classify(hid, h, m, days)
        execs = m.get("exec_venues", [])
        costs = [v["venues"][e]["round_trip_cost_bps"]["value"] for e in execs if e in v["venues"]]
        known = [c for c in costs if c is not None]
        rows.append({
            "id": hid, "status": h.get("status"), "tier": tier, "why": why,
            "market": m.get("market"), "signal_venues": m.get("signal_venues", []),
            "exec_venues": execs,
            "paper_executable": any(v["venues"].get(e, {}).get("paper_path", "n/a") != "n/a" for e in execs),
            "round_trip_cost_bps": min(known) if known else None,
            "cost_usd": sum(v["venues"].get(e, {}).get("cost_usd", 0) for e in set(m.get("signal_venues", []) + execs)),
            "trials": h.get("trials"), "days_recorded": days,
            "forward_days_needed": m.get("forward_days_needed"),
        })
    order = {t: i for i, (t, _) in enumerate(TIERS)}
    rows.sort(key=lambda r: (order[r["tier"]],
                             (r["forward_days_needed"] or 0) - r["days_recorded"],
                             r["id"]))
    markets = {}
    for r in rows:
        if r["tier"] != "rejected" and r["market"]:
            markets.setdefault(r["market"], []).append(r["id"])
    return {"checked": v.get("checked"), "rows": rows, "markets": markets,
            "market_names": v.get("markets", {})}


def to_markdown(s: dict) -> str:
    out = ["# Opportunity screen", "",
           f"Venue facts checked {s['checked']}. Ranks readiness for the next gate, not expected profit.", ""]
    for tier, desc in TIERS:
        rs = [r for r in s["rows"] if r["tier"] == tier]
        if not rs:
            continue
        out += [f"## {tier.replace('_', ' ').capitalize()}", "", desc, "",
                "| Hypothesis | Market | Signal data | Paper execution | Round trip (bps) | Data cost | Detail |",
                "|---|---|---|---|---|---|---|"]
        for r in rs:
            rt = "per-trade quote" if r["round_trip_cost_bps"] is None and "jupiter" in r["exec_venues"] else (
                r["round_trip_cost_bps"] if r["round_trip_cost_bps"] is not None else "unknown")
            ex = ", ".join(r["exec_venues"]) or "none"
            out.append(f"| {r['id']} | {r['market'] or '-'} | {', '.join(r['signal_venues']) or '-'} | {ex} | "
                       f"{rt} | ${r['cost_usd']} | {r['why']} |")
        out.append("")
    out += ["## Coverage by market", "", "| Market | Open hypotheses |", "|---|---|"]
    for mk, name in s["market_names"].items():
        out.append(f"| {mk} ({name}) | {', '.join(s['markets'].get(mk, [])) or 'none yet'} |")
    return "\n".join(out) + "\n"


def run(root: Path, datasets: Path | None = None) -> dict:
    s = screen(root / "config" / "venues.json", root / "research" / "hypotheses.json", datasets)
    (root / "reports").mkdir(exist_ok=True)
    (root / "reports" / "opportunity_screen.md").write_text(to_markdown(s))
    (root / "reports" / "opportunity_screen.json").write_text(json.dumps(s, indent=1, sort_keys=True) + "\n")
    return s

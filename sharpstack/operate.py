"""Broker-paper operational lifecycle (Alpaca PAPER account). An operational rehearsal, not a
qualified strategy: see docs/BROKER_PAPER.md.

One run (scheduled every few hours once approved):
  1. monitor     quotes from Alpaca's market data; mark positions; loss limits; kill switch
  2. sync        new broker fills and fees into SharpStack's own FIFO book; reconcile vs broker
  3. exits       protective stop per position (config), re-entry blocked until the signal resets
  4. signal      once per new complete daily close (Binance archive, same data as research and the
                 internal paper book): strategy targets, mapped to Alpaca symbols
  5. risk        CapitalAccount pre-trade checks and sizing under the approved limits
  6. submit      market orders to the paper API with deterministic client ids (idempotent)
  7. shutdown    a halt stops new orders; configured halts also flatten; resume needs Matt
  8. report      daily report incl. comparison with the internal paper book

The internal paper book (sharpstack/paper.py) is untouched and independent: it fills at Binance
hourly opens; this account fills at Alpaca's simulated prices. The difference is the venue and
execution gap, reported every day.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from .capital.account import CapitalAccount
from .capital.limits import load_approved
from .ledger import Ledger

ROOT = Path(__file__).resolve().parent.parent
CONF = ROOT / "config" / "broker_paper.json"
LEDGER = ROOT / "ledger" / "broker_paper.jsonl"
STATE = ROOT / "state" / "broker_paper"
REPORTS = ROOT / "reports" / "broker_paper"
LIMITS = ROOT / "config" / "capital" / "alpaca_paper_limits.json"


def _iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def latest_close(panel) -> str:
    return panel.dates[-1]


def signal_targets(panel, conf: dict) -> tuple[str, dict[str, float]]:
    """Targets at the latest complete close, from the frozen strategy definitions."""
    from .strategies import build
    i = len(panel.dates) - 1
    v = panel.view(i)
    out: dict[str, float] = {}
    for s in conf["strategies"]:
        strat = build(s["family"], s["params"])
        raw = strat.targets(v, {}, {})
        if raw is None:                      # not enough history: no decision rather than "flat"
            return panel.dates[i], None
        for sym, w in raw.items():
            if sym in conf["symbol_map"]:
                a = conf["symbol_map"][sym]
                out[a] = out.get(a, 0.0) + w * s["capital_share"]
    return panel.dates[i], out


def step(broker, panel, now: dt.datetime | None = None, conf: dict | None = None,
         limits_path: Path = LIMITS, approvals: Path | None = None, ledger_path: Path = LEDGER,
         state_dir: Path = STATE, reports: Path = REPORTS) -> dict:
    conf = conf or json.loads(CONF.read_text())
    now = now or dt.datetime.now(dt.timezone.utc)
    ts = _iso(now)
    lim, appr = load_approved(limits_path, approvals) if approvals else load_approved(limits_path)
    acct = CapitalAccount(lim, broker, ledger_path, state_dir, approval=appr, mode="operate")
    led: Ledger = acct.ledger
    recs = led.records()

    # 1-2. monitor, sync, reconcile
    mids = broker.mids()
    led.append("market_snapshot", {"ts": ts, "mids": mids})
    mon = acct.monitor(ts, mids)
    if acct.halted and acct.halted["reason"] in conf.get("flatten_on_halt", []) and acct.book.positions():
        fills = acct.emergency_flatten(ts, mids, {})
        led.append("auto_flatten", {"ts": ts, "reason": acct.halted["reason"], "orders": len(fills)})

    # 3. protective exits
    stopped = _stopped_symbols(recs)
    exits = []
    stop = conf.get("protective_stop_frac")
    if stop and not acct.halted:
        for sym, lots in acct.book.open_lots.items():
            q = sum(lt.qty for lt in lots)
            if q <= 0 or sym not in mids:
                continue
            avg = sum(lt.qty * lt.price for lt in lots) / q
            if mids[sym] <= avg * (1 - stop):
                exits.append(sym)
                led.append("protective_exit", {"ts": ts, "symbol": sym, "avg_entry": avg, "mid": mids[sym]})
        stopped |= set(exits)

    # 4. signal once per new close
    close, targets = signal_targets(panel, conf)
    if targets is None:
        led.append("decision_skipped", {"ts": ts, "close_date": close, "reason": "insufficient_history"})
        targets = _last_effective(recs)
        close = None
    decided = {r["payload"]["close_date"] for r in recs if r["kind"] == "decision"}
    new_decision = close is not None and close not in decided
    result = {"ts": ts, "close": close, "monitor": mon, "new_decision": new_decision, "exits": exits}
    for sym in list(stopped):
        if targets.get(sym, 0) <= 0:            # signal reset to flat: re-entry allowed again
            led.append("stop_reset", {"ts": ts, "symbol": sym, "close_date": close})
            stopped.discard(sym)
    if new_decision or exits:
        eff = {s: (0.0 if s in stopped else w) for s, w in targets.items()}
        for s in exits:
            eff[s] = 0.0
        if new_decision:
            led.append("decision", {"ts": ts, "close_date": close, "targets": targets, "effective": eff,
                                    "strategies": conf["strategies"]})
        else:
            eff = {s: w for s, w in _last_effective(recs).items()} | {s: 0.0 for s in exits}
        # 5-6. risk checks, sizing, submission (sells first); refs are Alpaca mids
        result["step"] = acct.step(ts, eff, mids, mids, {})
    # 8. report
    result["report"] = write_report(acct, mids, now, reports, conf)
    return result


def _stopped_symbols(recs) -> set:
    s = set()
    for r in recs:
        if r["kind"] == "protective_exit":
            s.add(r["payload"]["symbol"])
        elif r["kind"] == "stop_reset":
            s.discard(r["payload"]["symbol"])
    return s


def _last_effective(recs) -> dict:
    for r in reversed(recs):
        if r["kind"] == "decision":
            return r["payload"]["effective"]
    return {}


def write_report(acct: CapitalAccount, mids: dict, now: dt.datetime, out: Path, conf: dict) -> str:
    out.mkdir(parents=True, exist_ok=True)
    held = acct.book.positions()
    marks = {s: mids.get(s, 0.0) for s in held}
    eq = acct.book.equity(marks)
    lim = acct.lim
    gross = sum(q * marks[s] for s, q in held.items())
    today = now.strftime("%Y-%m-%d")
    fills_today = [r["payload"] for r in acct.ledger.records() if r["kind"] == "fill" and str(r["payload"]["ts"])[:10] == today]
    internal = _internal_comparison(conf)
    data = {
        "date": today, "generated_at": _iso(now), "environment": lim.environment,
        "equity": round(eq, 2), "cash": round(acct.book.cash, 2), "net_contributions": round(acct.net_contributions, 2),
        "pnl_total": round(eq - acct.net_contributions, 2), "realized": round(acct.book.realized(), 2),
        "unrealized": round(acct.book.unrealized(marks), 2),
        "positions": {s: {"qty": q, "mid": marks[s], "value": round(q * marks[s], 2)} for s, q in held.items()},
        "gross_exposure_frac": round(gross / eq, 4) if eq else 0.0,
        "limits": {"max_gross": lim.max_gross_exposure_frac, "max_position": lim.max_position_frac,
                   "max_account_equity_usd": lim.max_account_equity_usd, "max_drawdown": lim.max_drawdown_frac},
        "excess_above_cap_usd": round(max(0.0, eq - lim.max_account_equity_usd), 2),
        "fills_today": len(fills_today),
        "halted": acct.halted, "internal_book": internal,
    }
    (out / "latest.json").write_text(json.dumps(data, indent=1, default=str))
    md = [f"# Broker-paper daily report {today}", "",
          "Alpaca PAPER account. Operational rehearsal; the strategy did not pass the research gates.", "",
          "| Item | Value |", "|---|---|",
          f"| Equity | ${data['equity']:,.2f} |", f"| Net contributions | ${data['net_contributions']:,.2f} |",
          f"| P/L total | ${data['pnl_total']:,.2f} (realized {data['realized']:,.2f}, unrealized {data['unrealized']:,.2f}) |",
          f"| Gross exposure | {data['gross_exposure_frac']:.1%} (cap {lim.max_gross_exposure_frac:.0%}) |",
          f"| Above capital cap (idle, for manual withdrawal decision) | ${data['excess_above_cap_usd']:,.2f} |",
          f"| Fills today | {data['fills_today']} |",
          f"| Status | {'HALTED: ' + acct.halted['reason'] if acct.halted else 'running'} |", ""]
    if held:
        md += ["| Position | Qty | Mid | Value |", "|---|---|---|---|"]
        md += [f"| {s} | {p['qty']:.6f} | {p['mid']:,.2f} | ${p['value']:,.2f} |" for s, p in data["positions"].items()]
    if internal:
        md += ["", f"Internal paper book (same signals, Binance fills): {json.dumps(internal)}"]
    (out / f"{today}.md").write_text("\n".join(md) + "\n")
    return str(out / f"{today}.md")


def _internal_comparison(conf: dict) -> dict | None:
    p = ROOT / "reports" / "paper.json"
    if not p.exists():
        return None
    P = json.loads(p.read_text())
    out = {}
    for s in conf["strategies"]:
        sid = s.get("internal_id")
        st = P.get("strategies", {}).get(sid)
        if st and st.get("equity"):
            out[sid] = {"equity_index": round(st["equity"][-1] / st["equity"][0], 4), "last_date": st["dates"][-1]}
        elif st is not None:
            out[sid] = {"equity_index": None, "note": "no forward decisions yet"}
    return out

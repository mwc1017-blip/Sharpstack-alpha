"""Forward Validation Engine: the frozen paper book.

State lives only in the hash-chained ledger `ledger/paper.jsonl`. Every run folds the ledger,
appends new events and never rewrites old ones.

Rules that make it a real forward test:
- Decisions are stamped with the wall-clock time of the run that made them. A decision uses
  the latest COMPLETE daily close L, and only if the run happens within MAX_DECISION_AGE_H of
  that close. A run that comes later records `decision_missed` instead of deciding late.
- A decision is filled at the open of the first whole UTC hour that starts after the decision
  timestamp, from Binance's checksummed 1h archive (published the next day, so fills land on
  the following run). No price observed before the decision can fill it, so a delayed or
  missed run cannot produce a retrospective execution price.
- A newer decision cancels any older order that is still open, so orders never stack.
- Every write is keyed and idempotent: one decision per (strategy, close), one fill per
  (order, symbol), one mark per (strategy, date), one missed-run flag per day. A retried run
  appends only its own run records. The ledger chain is verified before anything is written.
- Strategies that failed historical qualification are labelled `experimental`.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path

from .costs import CostModel
from .data import fetch_hourly
from .engine import EPS, MAJORS, RiskLimits
from .ledger import Ledger, verify
from .market import Panel
from .strategies import benchmarks, build

ROOT = Path(__file__).resolve().parent.parent
BOOKS = ROOT / "paper" / "books"
CONF = ROOT / "paper" / "config.json"
LEDGER = ROOT / "ledger" / "paper.jsonl"
GATES = json.loads((ROOT / "config" / "gates.json").read_text())
MAX_DECISION_AGE_H = 30      # a close older than this at run time is not traded on
FILL_SEARCH_HOURS = 24       # hours searched for a usable bar before an order expires
PUBLISH_WAIT_DAYS = 3        # how long an order waits for the 1h archive to be published


def now_utc() -> dt.datetime:
    fixed = os.environ.get("SHARPSTACK_NOW")  # tests only
    return dt.datetime.fromisoformat(fixed) if fixed else dt.datetime.now(dt.UTC)


def _iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(ts: str) -> dt.datetime:
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _label(verdict: str) -> str:
    return {"accepted_for_paper": "qualified", "benchmark": "benchmark"}.get(verdict, "experimental")


# ---------------------------------------------------------------- freeze

def init(now: dt.datetime | None = None, supersede_reason: str | None = None) -> dict:
    """Freeze a paper book. Refuses if a book exists, unless superseding one that has not
    taken a single decision yet (the reason is then written to the ledger)."""
    now = now or now_utc()
    ledger = Ledger(LEDGER)
    if CONF.exists():
        old = json.loads(CONF.read_text())
        decided = [r for r in ledger.records() if r["kind"] == "decision"]
        if decided or not supersede_reason:
            raise SystemExit("A paper book is frozen. It can only be superseded before its first decision, with a reason.")
        ledger.append("paper_book_superseded", {"book": old.get("book", "v1"),
                                                "config_sha256": old["config_sha256"], "reason": supersede_reason})
        BOOKS.mkdir(parents=True, exist_ok=True)
        (BOOKS / f"{old.get('book', 'v1')}.json").write_text(json.dumps(old, indent=1))
    report = json.loads((ROOT / "reports" / "research.json").read_text())
    strategies = []
    for fam, f in sorted(report["families"].items()):
        fam_name, params = _parse_id(f["holdout_pick"])
        strategies.append({"family": fam_name, "params": params, "label": _label(f["verdict"]),
                           "research_verdict": f["verdict"], "research_reasons": f["reasons"]})
    for b in benchmarks():
        strategies.append({"family": b.family, "params": b.params, "label": "benchmark",
                           "research_verdict": "benchmark", "research_reasons": []})
    n_books = len(list(BOOKS.glob("*.json"))) if BOOKS.exists() else 0
    conf = {"book": f"v{n_books + 1}", "frozen_at_utc": _iso(now),
            "first_decision_close": now.date().isoformat(),
            "research_run_id": report["run_id"], "capital_usd": GATES["capital_paper_usd"],
            "risk_limits": GATES["risk_limits_paper"], "max_decision_age_h": MAX_DECISION_AGE_H,
            "fill_rule": "open of the first whole UTC hour after the decision timestamp (Binance 1h archive)",
            "strategies": strategies}
    conf["config_sha256"] = hashlib.sha256(json.dumps(conf, sort_keys=True).encode()).hexdigest()
    CONF.parent.mkdir(exist_ok=True)
    CONF.write_text(json.dumps(conf, indent=1))
    ledger.append("paper_book_frozen", conf)
    return conf


def _parse_id(sid: str) -> tuple[str, dict]:
    fam, rest = sid.split("(", 1)
    params = {}
    for kv in rest.rstrip(")").split(","):
        if not kv:
            continue
        k, v = kv.split("=")
        params[k] = {"True": True, "False": False}.get(v)
        if params[k] is None:
            params[k] = float(v) if "." in v else int(v)
    return fam, params


# ---------------------------------------------------------------- state

class Book:
    """One strategy's paper account, rebuilt from ledger events only."""

    def __init__(self, sid: str, capital: float):
        self.sid = sid
        self.cash = capital
        self.capital0 = capital
        self.qty: dict[str, float] = {}
        self.basis: dict[str, float] = {}
        self.opened: dict[str, str] = {}
        self.last_px: dict[str, float] = {}
        self.peak = capital
        self.halted_on: str | None = None
        self.decisions: dict[str, dict] = {}     # close_date -> decision payload
        self.done_legs: set[tuple[str, str]] = set()
        self.closed_orders: set[str] = set()
        self.missed: set[str] = set()
        self.marks: dict[str, dict] = {}
        self.realized = 0.0
        self.costs = 0.0
        self.trades: list[dict] = []
        self.strategy_state: dict = {}

    def apply_fill(self, e: dict) -> None:
        sym, units, px = e["symbol"], e["units"], e["px"]
        self.done_legs.add((e["order_id"], sym))
        self.costs += e["cost_usd"]
        if e["side"] == "buy":
            self.cash -= units * px
            self.qty[sym] = self.qty.get(sym, 0.0) + units
            self.basis[sym] = self.basis.get(sym, 0.0) + units * px
            self.opened.setdefault(sym, e["hour_utc"])
        else:
            frac = units / self.qty[sym]
            b = self.basis[sym] * frac
            pnl = units * px - b
            self.cash += units * px
            self.realized += pnl
            self.qty[sym] -= units
            self.basis[sym] -= b
            if self.qty[sym] <= EPS * max(1.0, units):
                self.trades.append({"symbol": sym, "opened": self.opened.pop(sym, None), "closed": e["hour_utc"],
                                    "pnl": pnl, "ret": pnl / b if b else 0.0, "reason": e.get("reason", "signal")})
                self.qty.pop(sym, None)
                self.basis.pop(sym, None)
        self.last_px[sym] = e["ref_px"]

    def value(self) -> float:
        return self.cash + sum(q * self.last_px.get(s, 0.0) for s, q in self.qty.items())

    def weights(self) -> dict[str, float]:
        eq = self.value()
        return {s: q * self.last_px[s] / eq for s, q in self.qty.items() if eq > 0 and q > EPS}

    def open_orders(self) -> list[dict]:
        return [d for d in self.decisions.values() if d["order_id"] not in self.closed_orders
                and any((d["order_id"], lg["symbol"]) not in self.done_legs for lg in d["legs"])]


def fold(records: list[dict], conf: dict) -> dict[str, Book]:
    books: dict[str, Book] = {}
    live = False
    for r in records:
        k, p = r["kind"], r["payload"]
        if k == "paper_book_frozen":
            live = p["config_sha256"] == conf["config_sha256"]
            books = {}
            continue
        if not live or "strategy" not in p:
            continue
        b = books.setdefault(p["strategy"], Book(p["strategy"], conf["capital_usd"]))
        if k == "decision":
            b.decisions[p["close_date"]] = p
            b.strategy_state = p.get("strategy_state", b.strategy_state)
        elif k == "fill":
            b.apply_fill(p)
        elif k in ("order_expired", "order_cancelled"):
            b.closed_orders.add(p["order_id"])
        elif k == "order_failed":
            b.done_legs.add((p["order_id"], p["symbol"]))
        elif k == "decision_missed":
            b.missed.add(p["close_date"])
        elif k == "mark":
            b.marks[p["date"]] = p
            b.last_px.update(p["prices"])
            b.peak = max(b.peak, p["equity"])
        elif k == "kill_switch":
            b.halted_on = p["date"]
    return books


# ---------------------------------------------------------------- the run

def step(panel: Panel | None = None, now: dt.datetime | None = None, hourly=fetch_hourly) -> dict:
    now = now or now_utc()
    chk = verify(LEDGER)
    if not chk["ok"]:
        raise SystemExit(f"paper ledger failed verification at seq {chk['first_bad_seq']} ({chk['reason']}); refusing to write")
    conf = json.loads(CONF.read_text())
    ledger = Ledger(LEDGER)
    records = ledger.records()
    panel = panel or Panel.load()
    L = panel.dates[-1]
    run_id = hashlib.sha256(f"{_iso(now)}|{L}".encode()).hexdigest()[:12]
    ledger.append("run_started", {"run_id": run_id, "wall_utc": _iso(now), "latest_complete_close": L,
                                  "dropped_incomplete": panel.dropped_incomplete})
    _record_missed_runs(ledger, records, conf, now)
    books = fold(records, conf)
    lim = RiskLimits(**conf["risk_limits"])
    costs = CostModel()
    cache: dict[tuple[str, str], list | None] = {}

    def hours(sym, day):
        if (sym, day) not in cache:
            cache[(sym, day)] = hourly(sym, day)
        return cache[(sym, day)]

    equity = {}
    for sc in conf["strategies"]:
        strat = build(sc["family"], sc["params"])
        b = books.setdefault(strat.id, Book(strat.id, conf["capital_usd"]))
        _fill_open_orders(ledger, b, costs, now, hours)
        _mark(ledger, b, panel, conf["first_decision_close"], now)
        _risk(ledger, b, lim, L)
        _decide(ledger, b, strat, sc, panel, lim, now, conf["first_decision_close"])
        equity[strat.id] = round(b.value(), 2)
    ledger.append("run_finished", {"run_id": run_id, "equity": equity})
    write_report(conf, ledger.records())
    return {"run_id": run_id, "latest_complete_close": L, "equity": equity}


def _record_missed_runs(ledger: Ledger, records: list[dict], conf: dict, now: dt.datetime) -> None:
    first = dt.date.fromisoformat(conf["first_decision_close"]) + dt.timedelta(days=1)
    ran = {r["payload"]["wall_utc"][:10] for r in records if r["kind"] == "run_started"}
    flagged = {r["payload"]["day"] for r in records if r["kind"] == "missed_run"}
    d = first
    while d < now.date():
        if d.isoformat() not in ran and d.isoformat() not in flagged:
            ledger.append("missed_run", {"day": d.isoformat(), "detected_at": _iso(now)})
        d += dt.timedelta(days=1)


def _fill_open_orders(ledger, b: Book, costs: CostModel, now, hours) -> None:
    for dec in sorted(b.open_orders(), key=lambda d: d["close_date"]):
        oid = dec["order_id"]
        t0 = _parse(dec["decision_utc"])
        first_hour = t0.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
        waiting = False
        for lg in sorted(dec["legs"], key=lambda x: x["side"] != "sell"):  # sells fund buys
            if (oid, lg["symbol"]) in b.done_legs:
                continue
            bar = None
            for h in range(FILL_SEARCH_HOURS):
                t = first_hour + dt.timedelta(hours=h)
                rows = hours(lg["symbol"], t.date().isoformat())
                if rows is None:
                    waiting = waiting or (now - first_hour < dt.timedelta(days=PUBLISH_WAIT_DAYS))
                    break
                row = next((r for r in rows if r["hour_utc"] == t.strftime("%Y-%m-%dT%H:00Z")), None)
                if row and row["open"] > 0 and row["quote_volume"] > 0:
                    bar = (t, row)
                    break
            if bar is None:
                continue
            t, row = bar
            px0 = row["open"]
            scale = min(1.0, b.capital0 / max(b.value(), EPS))
            if lg["side"] == "sell":
                held = b.qty.get(lg["symbol"], 0.0)
                units = held if lg["units"] == "all" else min(lg["units"], held)
                if units <= EPS:
                    ledger.append("order_failed", {"strategy": b.sid, "order_id": oid, "symbol": lg["symbol"], "reason": "nothing_to_sell"})
                    b.done_legs.add((oid, lg["symbol"]))
                    continue
                bps = costs.per_side_bps(units * px0 * scale, lg["adv"], lg["sigma"])
                px = px0 * (1 - bps / 1e4)
            else:
                want = lg["units"] * px0
                notional = min(want, costs.clip(want * scale, lg["adv"]) / scale)
                bps = costs.per_side_bps(notional * scale, lg["adv"], lg["sigma"])
                notional = min(notional, max(b.cash, 0.0) / (1 + bps / 1e4))
                if notional <= EPS:
                    ledger.append("order_failed", {"strategy": b.sid, "order_id": oid, "symbol": lg["symbol"], "reason": "insufficient_cash"})
                    b.done_legs.add((oid, lg["symbol"]))
                    continue
                px = px0 * (1 + bps / 1e4)
                units = notional / px0
            e = {"strategy": b.sid, "order_id": oid, "symbol": lg["symbol"], "side": lg["side"], "units": units,
                 "px": px, "ref_px": px0, "hour_utc": t.strftime("%Y-%m-%dT%H:00Z"), "cost_bps": round(bps, 3),
                 "cost_usd": units * px0 * bps / 1e4, "decision_utc": dec["decision_utc"],
                 "partial": lg["side"] == "buy" and units * px0 < lg["units"] * px0 * 0.999,
                 "reason": lg.get("reason", "signal")}
            ledger.append("fill", e)
            b.apply_fill(e)
        remaining = [lg["symbol"] for lg in dec["legs"] if (oid, lg["symbol"]) not in b.done_legs]
        if remaining and not waiting:
            ledger.append("order_expired", {"strategy": b.sid, "order_id": oid, "symbols": remaining,
                                            "reason": "no usable hourly bar in the fill window"})
            b.closed_orders.add(oid)


def _mark(ledger, b: Book, panel: Panel, start: str, now) -> None:
    if start not in panel.index:
        return
    for i in range(panel.index[start], len(panel.dates)):
        d = panel.dates[i]
        if d in b.marks:
            continue
        for s in list(b.qty):
            bar = panel.bar(s, i)
            if bar is not None and bar.good:
                b.last_px[s] = bar.close
            elif bar is not None and bar.reason == "suspect_jump":
                b.last_px[s] = min(bar.close, b.last_px.get(s, bar.close))
        eq = b.value()
        b.peak = max(b.peak, eq)
        close_t = dt.datetime.fromisoformat(d).replace(tzinfo=dt.UTC) + dt.timedelta(days=1)
        e = {"strategy": b.sid, "date": d, "equity": round(eq, 2), "cash": round(b.cash, 2),
             "exposure": round(sum(b.weights().values()), 4), "drawdown": round(1 - eq / b.peak, 4),
             "realized": round(b.realized, 2), "costs": round(b.costs, 2),
             "unrealized": round(sum(q * b.last_px[s] for s, q in b.qty.items()) - sum(b.basis.values()), 2),
             "prices": {s: b.last_px[s] for s in b.qty},
             "backfilled": now - close_t > dt.timedelta(hours=MAX_DECISION_AGE_H)}
        ledger.append("mark", e)
        b.marks[d] = e


def _risk(ledger, b: Book, lim: RiskLimits, L: str) -> None:
    dd = 1 - b.value() / b.peak if b.peak > 0 else 0.0
    if lim.kill_dd is not None and b.halted_on is None and dd >= lim.kill_dd:
        b.halted_on = L
        ledger.append("kill_switch", {"strategy": b.sid, "date": L, "drawdown": round(dd, 4)})


def _decide(ledger, b: Book, strat, sc, panel: Panel, lim: RiskLimits, now, start: str) -> None:
    L = panel.dates[-1]
    if L < start or start not in panel.index or L in b.decisions:
        return
    if b.halted_on and not b.qty:
        return
    i = panel.index[L]
    close_time = dt.datetime.fromisoformat(L).replace(tzinfo=dt.UTC) + dt.timedelta(days=1)
    last = max(b.decisions) if b.decisions else None
    lo = panel.index[last] + 1 if last else panel.index[start]
    due = [j for j in range(lo, i + 1) if strat.is_rebalance_day(j) or b.halted_on]
    stale = now - close_time > dt.timedelta(hours=MAX_DECISION_AGE_H)
    for j in due:
        d = panel.dates[j]
        if (j != i or stale) and d not in b.missed:
            ledger.append("decision_missed", {"strategy": b.sid, "close_date": d,
                                              "reason": "close too old at run time" if j == i else "no run within the decision window"})
            b.missed.add(d)
    if stale or not due:
        return
    v = panel.view(i)
    rejected = []
    if b.halted_on:
        targets = {}
    else:
        ok, why = panel.data_gate(i, v.universe())
        if not ok:
            ledger.append("data_gate_failed", {"strategy": b.sid, "close_date": L, "reason": why})
            return
        raw = strat.targets(v, b.weights(), b.strategy_state) or {}
        targets, cur = {}, b.weights()
        for s, w in sorted(raw.items()):
            if w <= 0:
                continue
            if not v.good(s):
                rejected.append({"symbol": s, "reason": "bad_or_missing_bar"})
                continue
            if s not in cur and panel.adv(s, i) < lim.min_adv:
                rejected.append({"symbol": s, "reason": "illiquid"})
                continue
            targets[s] = min(w, lim.major_max_weight if s in MAJORS else lim.max_weight)
        gross = sum(targets.values())
        if gross > lim.max_gross:
            targets = {s: w * lim.max_gross / gross for s, w in targets.items()}
    for old in b.open_orders():  # a newer decision supersedes any order still open
        ledger.append("order_cancelled", {"strategy": b.sid, "order_id": old["order_id"], "reason": "superseded"})
        b.closed_orders.add(old["order_id"])
    eq, cur, legs, signals = b.value(), b.weights(), [], []
    for s in sorted(set(targets) | set(b.qty)):
        a, w = cur.get(s, 0.0), targets.get(s, 0.0)
        if (a == 0) == (w == 0) and abs(w - a) < lim.min_trade_frac:
            continue
        bar = panel.bar(s, i)
        px = b.last_px.get(s) or (bar.close if bar else None)
        if not px:
            continue
        delta = w * eq / px - b.qty.get(s, 0.0)
        legs.append({"symbol": s, "side": "buy" if delta > 0 else "sell", "units": "all" if w == 0 else abs(delta),
                     "adv": panel.adv(s, i), "sigma": panel.vol(s, i), "target_w": round(w, 4),
                     "reason": "kill_switch_flatten" if b.halted_on else "signal"})
        signals.append({"symbol": s, "from_w": round(a, 4), "to_w": round(w, 4)})
    dec = {"strategy": b.sid, "label": sc["label"], "close_date": L, "decision_utc": _iso(now),
           "order_id": hashlib.sha256(f"{b.sid}|{L}".encode()).hexdigest()[:16],
           "catch_up": due[-1] != i, "targets": {s: round(w, 4) for s, w in targets.items()},
           "signals": signals, "rejected": rejected, "legs": legs, "strategy_state": b.strategy_state}
    ledger.append("decision", dec)
    b.decisions[L] = dec


# ---------------------------------------------------------------- report

def write_report(conf: dict, records: list[dict]) -> dict:
    books = fold(records, conf)
    runs = [r["payload"] for r in records if r["kind"] == "run_started"]
    after = [r for r in records if r["kind"] != "paper_book_frozen"]
    out = {"book": conf.get("book"), "frozen_at_utc": conf["frozen_at_utc"],
           "first_decision_close": conf["first_decision_close"],
           "last_run_utc": runs[-1]["wall_utc"] if runs else None,
           "latest_complete_close": runs[-1]["latest_complete_close"] if runs else None,
           "missed_runs": [r["payload"]["day"] for r in after if r["kind"] == "missed_run"],
           "decisions_missed": sum(1 for r in after if r["kind"] == "decision_missed"),
           "orders_expired": sum(1 for r in after if r["kind"] == "order_expired"),
           "strategies": {}}
    for sc in conf["strategies"]:
        sid = build(sc["family"], sc["params"]).id
        b = books.get(sid) or Book(sid, conf["capital_usd"])
        marks = [b.marks[d] for d in sorted(b.marks)]
        out["strategies"][sid] = {
            "family": sc["family"], "label": sc["label"], "dates": [m["date"] for m in marks],
            "equity": [m["equity"] for m in marks], "exposure": [m["exposure"] for m in marks],
            "drawdown": [m["drawdown"] for m in marks], "realized_pnl": b.realized,
            "unrealized_pnl": marks[-1]["unrealized"] if marks else 0.0, "costs_paid": b.costs,
            "positions": {s: round(w, 4) for s, w in b.weights().items()}, "trades": b.trades[-50:],
            "decisions": len(b.decisions), "open_orders": len(b.open_orders()),
            "fills": sum(1 for r in records if r["kind"] == "fill" and r["payload"]["strategy"] == sid),
            "halted_on": b.halted_on}
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "paper.json").write_text(json.dumps(out, indent=1, default=float))
    return out

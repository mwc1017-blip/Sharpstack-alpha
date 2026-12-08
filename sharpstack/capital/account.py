"""Simulated capital account: deterministic sizing, pre-trade checks, kill switch,
reconciliation and accounting around a broker (only `SimBroker` exists).

Order of every step, all deterministic:
  1. halted?            -> record and do nothing (only a human-approved resume clears a halt)
  2. mark to market     -> daily-loss and drawdown limits; a breach halts before any order
  3. size               -> capital at risk = min(equity, max_account_equity); per-symbol and gross caps
  4. pre-trade checks   -> allowed symbols, long only, order notional, orders/day, daily turnover
  5. submit (sells first), record fills in SharpStack's own FIFO book
  6. reconcile          -> SharpStack's book vs the broker's own record; a break halts

Every decision, rejection, fill, reconciliation and halt goes into a hash-chained ledger.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..ledger import Ledger
from .accounting import Book
from .broker import Broker, Order
from .limits import Limits

HALT_FILE_NAME = "HALT"
COOLING_OFF_DAYS = 30     # docs/CAPITAL_POLICY.md: no deposit within 30 days of a loss halt


def _day(ts: str):
    import datetime as _dt
    return _dt.date.fromisoformat(ts[:10])   # creating this file in the state directory halts at the next step


class CapitalAccount:
    def __init__(self, limits: Limits, broker: Broker, ledger_path: Path, state_dir: Path,
                 approval: dict | None, mode: str = "operate", min_trade_frac: float = 0.02):
        if mode == "operate" and not approval:
            raise PermissionError("operating an account needs approved limits (approvals/capital/)")
        if broker.environment != limits.environment:
            raise PermissionError(f"broker is {broker.environment}, limits are for {limits.environment}")
        self.lim, self.broker, self.mode = limits, broker, mode
        self.min_trade_frac = min_trade_frac   # same no-churn threshold as the research engine
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ledger = Ledger(ledger_path)
        self.book = Book()
        self.halted: dict | None = None
        self.peak = 0.0
        self.day = None
        self.day_start_equity = 0.0
        self.day_turnover = 0.0
        self.day_orders = 0
        self.last_equity: float | None = None
        self.applied: set[str] = set()
        self.net_contributions = 0.0
        if self.ledger.records():
            self._restore()
            return
        self.ledger.append("account_opened", {"mode": mode, "environment": limits.environment,
                                              "limits": limits.__dict__ | {"allowed_symbols": list(limits.allowed_symbols)},
                                              "approval": approval})

    # ---------------------------------------------------------------- manual actions
    def deposit(self, amount: float, ts: str, approval: dict | None = None) -> None:
        """Manual funding only (docs/CAPITAL_POLICY.md). Strategy and runner code never call this.
        In operate mode it needs an approval naming the amount. It is refused while halted, and while
        the account is below its net contributions unless the approval says it is a deliberate
        exception: losses are never replenished automatically or by default."""
        if self.mode == "operate":
            if not approval or approval.get("type") != "deposit" or approval.get("amount") != amount \
                    or not approval.get("approved_by"):
                raise PermissionError("a deposit needs an approval naming its amount (approvals/capital/)")
            if self.halted:
                raise PermissionError("no deposits while halted: resolve the halt first")
            if self.last_equity is not None and self.last_equity < self.net_contributions \
                    and not approval.get("below_water_exception"):
                raise PermissionError("account is below net contributions: no replenishment of losses")
            recent = [r for r in self.ledger.records() if r["kind"] == "halt"
                      and r["payload"].get("reason") in ("max_drawdown", "max_daily_loss")
                      and 0 <= (_day(ts) - _day(r["payload"]["ts"])).days < COOLING_OFF_DAYS]
            if recent:
                raise PermissionError(f"no deposits within {COOLING_OFF_DAYS} days of a loss halt")
        if hasattr(self.broker, "deposit"):
            self.broker.deposit(amount)
        self.book.deposit(amount, ts)
        self.net_contributions += amount
        if self.last_equity is not None:
            self.last_equity += amount
        self.ledger.append("deposit", {"ts": ts, "amount": amount, "approval": approval,
                                       "by": "human" if approval else "human (simulated replay)"})

    def record_withdrawal(self, amount: float, ts: str, approval: dict) -> None:
        """Records a withdrawal Matt made himself at the broker. Never initiates a transfer."""
        if not approval or approval.get("type") != "withdrawal" or approval.get("amount") != amount \
                or not approval.get("approved_by"):
            raise PermissionError("a withdrawal record needs an approval naming its amount")
        if amount > self.book.cash + 1e-9:
            raise ValueError("withdrawal exceeds uninvested cash")
        self.book.withdraw(amount, ts)
        self.net_contributions -= amount
        if self.last_equity is not None:
            self.last_equity -= amount
        self.ledger.append("withdrawal", {"ts": ts, "amount": amount, "approval": approval})

    def halt(self, reason: str, ts: str, detail: dict | None = None) -> None:
        if self.halted:
            return
        self.halted = {"reason": reason, "ts": ts, "detail": detail or {}}
        rec = self.ledger.append("halt", self.halted)
        self.halted["seq"] = rec["seq"]

    def resume(self, approval: dict, ts: str) -> None:
        """A halt is cleared only by a human approval naming that halt's ledger sequence."""
        if not self.halted:
            return
        if approval.get("resume_halt_seq") != self.halted["seq"] or not approval.get("approved_by"):
            raise PermissionError("resume needs a human approval naming this halt's ledger seq")
        if (self.state_dir / HALT_FILE_NAME).exists():
            raise PermissionError("remove the HALT file before resuming")
        self.ledger.append("resume", {"ts": ts, "halt_seq": self.halted["seq"], "approval": approval})
        self.halted = None

    def emergency_flatten(self, ts: str, prices: dict[str, float], cost_bps: dict[str, float]) -> list:
        """Sell everything. Allowed while halted; triggered by a human or by a configured halt."""
        acks = []
        for sym, q in sorted(self.book.positions().items()):
            o = Order(f"{ts[:13]}-{sym}-flatten", sym, "sell", q, prices.get(sym, 0.0))
            self.ledger.append("order_submitted", {"ts": ts, "order": o.__dict__, "flatten": True})
            ack = self.broker.submit(o, prices.get(sym, 0.0), cost_bps.get(sym, 0.0), ts)
            if ack is not None:
                acks.append(ack)
        self.sync_fills(ts)
        return acks

    # ---------------------------------------------------------------- the daily step
    def step(self, ts: str, targets: dict[str, float], ref_prices: dict[str, float],
             exec_prices: dict[str, float], cost_bps: dict[str, float]) -> dict:
        lim = self.lim
        if (self.state_dir / HALT_FILE_NAME).exists():
            self.halt("manual_halt_file", ts)
        if self.halted:
            return self._skip(ts, ref_prices)

        marks = {s: ref_prices[s] for s in self.book.positions()}
        missing = [s for s in self.book.positions() if s not in ref_prices]
        if missing:
            self.halt("missing_price_for_held_symbol", ts, {"symbols": missing})
            self.ledger.append("step_skipped", {"ts": ts, "halted": self.halted["reason"]})
            return {"ts": ts, "halted": self.halted["reason"], "orders": 0, "equity": self.last_equity}
        equity = self.book.equity(marks)
        if ts[:10] != self.day:
            start = self.last_equity if self.last_equity else equity   # previous step's close
            self.day, self.day_start_equity, self.day_turnover, self.day_orders = ts[:10], start, 0.0, 0
        self.peak = max(self.peak, equity)
        dd = 1 - equity / self.peak if self.peak > 0 else 0.0
        dl = 1 - equity / self.day_start_equity if self.day_start_equity > 0 else 0.0
        if dd >= lim.max_drawdown_frac:
            self.halt("max_drawdown", ts, {"drawdown": round(dd, 4), "equity": round(equity, 2)})
        elif dl >= lim.max_daily_loss_frac:
            self.halt("max_daily_loss", ts, {"daily_loss": round(dl, 4), "equity": round(equity, 2)})
        if self.halted:
            return self._skip(ts, ref_prices)

        # sizing --------------------------------------------------------------------
        at_risk = min(equity, lim.max_account_equity_usd)
        clean, rejected = {}, []
        for sym, w in sorted(targets.items()):
            if w < 0:
                rejected.append((sym, "short_not_allowed"))
                continue
            if lim.allowed_symbols and sym not in lim.allowed_symbols:
                rejected.append((sym, "symbol_not_allowed"))
                continue
            if sym not in ref_prices or sym not in exec_prices:
                rejected.append((sym, "no_price"))
                continue
            if w > lim.max_position_frac:
                rejected.append((sym, f"clipped_to_max_position_{lim.max_position_frac}"))
                w = lim.max_position_frac
            if w > 0:
                clean[sym] = w
        gross = sum(clean.values())
        if gross > lim.max_gross_exposure_frac:
            clean = {s: w * lim.max_gross_exposure_frac / gross for s, w in clean.items()}
        for sym, why in rejected:
            self.ledger.append("target_adjusted", {"ts": ts, "symbol": sym, "reason": why})

        # orders: sells first so buys are funded ------------------------------------
        held = self.book.positions()
        orders = []
        for sym in sorted(set(held) | set(clean)):
            if sym not in ref_prices:
                continue
            want_qty = clean.get(sym, 0.0) * at_risk / ref_prices[sym]
            dq = want_qty - held.get(sym, 0.0)
            full_exit = want_qty == 0 and dq < 0
            if abs(dq) * ref_prices[sym] < max(1.0, self.min_trade_frac * at_risk) and not full_exit:
                continue
            side = "buy" if dq > 0 else "sell"
            orders.append(Order(f"{ts[:10]}-{sym}-{side}", sym, side, abs(dq), ref_prices[sym]))
        orders.sort(key=lambda o: (o.side != "sell", o.symbol))

        for o in orders:
            notional = o.qty * o.ref_price
            reason = None
            if self.day_orders >= lim.max_orders_per_day:
                reason = "max_orders_per_day"
            elif o.side == "buy" and self.day_turnover + notional > lim.max_daily_turnover_frac * at_risk:
                reason = "max_daily_turnover"
            if reason:
                self.ledger.append("order_rejected", {"ts": ts, "order": o.__dict__, "reason": reason})
                continue
            if notional > lim.max_order_notional_usd:
                o = Order(o.client_id, o.symbol, o.side, lim.max_order_notional_usd / o.ref_price, o.ref_price)
                self.ledger.append("order_clipped", {"ts": ts, "client_id": o.client_id,
                                                     "from_notional": round(notional, 2),
                                                     "to_notional": lim.max_order_notional_usd})
            self.ledger.append("order_submitted", {"ts": ts, "order": o.__dict__})
            ack = self.broker.submit(o, exec_prices.get(o.symbol, o.ref_price), cost_bps.get(o.symbol, 0.0), ts)
            self.day_orders += 1
            self.day_turnover += o.qty * o.ref_price    # counted at submission, so the cap holds within a step
            if ack is None:
                self.ledger.append("order_not_accepted", {"ts": ts, "client_id": o.client_id})
        n_filled = self.sync_fills(ts)
        self.sync_fees(ts)

        rec = self.reconcile(ts, ref_prices)
        marks = {s: ref_prices.get(s, 0.0) for s in self.book.positions()}
        out = {"ts": ts, "equity": round(self.book.equity(marks), 2), "orders": len(orders), "fills": n_filled,
               "realized": round(self.book.realized(), 2), "unrealized": round(self.book.unrealized(marks), 2),
               "reconciled": rec["ok"], "halted": self.halted["reason"] if self.halted else None}
        self.last_equity = out["equity"]
        self.ledger.append("step", out)
        return out

    def _skip(self, ts: str, prices: dict[str, float]) -> dict:
        held = self.book.positions()
        eq = self.book.equity({s: prices[s] for s in held}) if all(s in prices for s in held) else self.last_equity
        out = {"ts": ts, "halted": self.halted["reason"], "orders": 0, "fills": 0, "equity": round(eq, 2),
               "realized": round(self.book.realized(), 2),
               "unrealized": round(self.book.unrealized({s: prices.get(s, 0.0) for s in held}), 2) if all(s in prices for s in held) else None}
        self.ledger.append("step_skipped", out)
        return out

    def sync_fills(self, ts: str) -> int:
        """Apply every broker fill not yet in the book (brokers may fill after the step)."""
        n = 0
        for f in self.broker.fills():
            if f.fill_id in self.applied:
                continue
            self.book.apply(f)
            self.applied.add(f.fill_id)
            self.ledger.append("fill", f.__dict__ | {"synced_at": ts})
            n += 1
        return n

    def sync_fees(self, ts: str) -> int:
        """Apply broker fee activities not yet booked (e.g. Alpaca crypto fees, CFEE)."""
        if not hasattr(self.broker, "fee_activities"):
            return 0
        n = 0
        for a in self.broker.fee_activities():
            if ("fee-" + str(a.get("id"))) in self.applied:
                continue
            p = {"id": str(a.get("id")), "ts": a.get("date") or a.get("transaction_time") or ts,
                 "symbol": self._norm_symbol(a.get("symbol")), "qty": a.get("qty"), "net_amount": a.get("net_amount")}
            self._apply_fee(p)
            self.ledger.append("fee", p)
            n += 1
        return n

    def _norm_symbol(self, s):
        return getattr(self.broker, "_norm", {}).get(s, s)

    def _apply_fee(self, p: dict) -> None:
        if p.get("qty") not in (None, "", 0, "0") and p.get("symbol"):
            self.book.fee_in_kind(p["symbol"], abs(float(p["qty"])), p["ts"], p["id"])
        elif p.get("net_amount") not in (None, ""):
            self.book.fee_in_cash(abs(float(p["net_amount"])), p["ts"], p["id"])
        self.applied.add("fee-" + p["id"])

    def monitor(self, ts: str, marks: dict[str, float]) -> dict:
        """Between decisions: book new fills and fees, mark, check loss limits, reconcile."""
        self.sync_fills(ts)
        self.sync_fees(ts)
        held = self.book.positions()
        if any(s not in marks for s in held):
            self.halt("missing_price_for_held_symbol", ts, {"symbols": [s for s in held if s not in marks]})
            eq = self.last_equity
        else:
            eq = self.book.equity(marks)
            self.peak = max(self.peak, eq)
            dd = 1 - eq / self.peak if self.peak > 0 else 0.0
            if dd >= self.lim.max_drawdown_frac:
                self.halt("max_drawdown", ts, {"drawdown": round(dd, 4), "equity": round(eq, 2)})
            if ts[:10] == self.day and self.day_start_equity:
                dl = 1 - eq / self.day_start_equity
                if dl >= self.lim.max_daily_loss_frac:
                    self.halt("max_daily_loss", ts, {"daily_loss": round(dl, 4), "equity": round(eq, 2)})
        rec = self.reconcile(ts, marks)
        out = {"ts": ts, "equity": None if eq is None else round(eq, 2), "positions": held,
               "unrealized": round(self.book.unrealized(marks), 2) if all(s in marks for s in held) else None,
               "realized": round(self.book.realized(), 2), "reconciled": rec["ok"],
               "halted": self.halted["reason"] if self.halted else None}
        self.ledger.append("monitor", out)
        return out

    def reconcile(self, ts: str, prices: dict[str, float]) -> dict:
        """SharpStack's own book vs the broker's record, valued at the given prices. Deferred while
        the broker still has open orders (their fills are not final yet)."""
        open_orders = self.broker.open_orders() if hasattr(self.broker, "open_orders") else []
        if open_orders:
            r = {"ts": ts, "ok": None, "deferred": True, "open_orders": len(open_orders)}
            self.ledger.append("reconciliation", r)
            return r
        mine, theirs = self.book.positions(), self.broker.positions()
        diffs = {}
        for s in sorted(set(mine) | set(theirs)):
            d = (mine.get(s, 0.0) - theirs.get(s, 0.0)) * prices.get(s, 0.0)
            if abs(d) > self.lim.reconcile_tolerance_usd:
                diffs[s] = round(d, 2)
        cash_diff = self.book.cash - self.broker.cash()
        ok = not diffs and abs(cash_diff) <= self.lim.reconcile_tolerance_usd
        r = {"ts": ts, "ok": ok, "position_diffs_usd": diffs, "cash_diff_usd": round(cash_diff, 4)}
        self.ledger.append("reconciliation", r)
        if not ok:
            self.halt("reconciliation_break", ts, r)
        return r


def _restore_impl(self) -> None:
    """Rebuild state from the ledger (event sourcing): the ledger is the account's state."""
    from .broker import Fill
    for r in self.ledger.records():
        k, p = r["kind"], r["payload"]
        if k == "deposit":
            self.book.deposit(p["amount"], p["ts"])
            self.net_contributions += p["amount"]
        elif k == "withdrawal":
            self.book.withdraw(p["amount"], p["ts"])
            self.net_contributions -= p["amount"]
        elif k == "fill":
            f = Fill(**{x: p[x] for x in ("fill_id", "client_id", "symbol", "side", "qty", "price", "fee", "ts")})
            self.book.apply(f)
            self.applied.add(f.fill_id)
        elif k == "fee":
            self._apply_fee(p)
        elif k == "halt":
            self.halted = dict(p, seq=r["seq"])
        elif k == "resume":
            self.halted = None
        elif k in ("step", "step_skipped") and p.get("equity") is not None:
            self.last_equity = p["equity"]
            self.peak = max(self.peak, p["equity"])
            if p["ts"][:10] != self.day:
                self.day, self.day_turnover, self.day_orders = p["ts"][:10], 0.0, 0
        elif k == "order_submitted" and p["ts"][:10] == self.day:
            self.day_orders += 1
            self.day_turnover += p["order"]["qty"] * p["order"]["ref_price"]
    self.ledger.append("account_restored", {"records": len(self.ledger.records()), "halted": bool(self.halted),
                                            "positions": self.book.positions(), "cash": round(self.book.cash, 2)})


CapitalAccount._restore = _restore_impl


def load_approval_file(path: Path) -> dict:
    return json.loads(Path(path).read_text())

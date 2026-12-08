"""Simulated capital management: limits, approvals, sizing, kill switch, reconciliation,
accounting. Synthetic prices only."""

import ast
import csv
import json
import tempfile
import unittest
from pathlib import Path

from sharpstack.capital.account import HALT_FILE_NAME, CapitalAccount
from sharpstack.capital.accounting import Book
from sharpstack.capital.broker import Fill, Order, SimBroker, make_broker
from sharpstack.capital.limits import (Limits, LimitsNotApproved, LiveExecutionDisabled, file_sha256,
                                       load_approved)
from sharpstack.ledger import verify

ROOT = Path(__file__).resolve().parent.parent
BASE = {"version": 1, "environment": "paper", "max_account_equity_usd": 1000, "max_gross_exposure_frac": 1.0,
        "max_position_frac": 0.5, "max_order_notional_usd": 400, "max_daily_turnover_frac": 2.0,
        "max_daily_loss_frac": 0.10, "max_drawdown_frac": 0.25, "max_orders_per_day": 10,
        "allowed_symbols": [], "reconcile_tolerance_usd": 0.01, "long_only": True}


class Tmp(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def acct(self, deposit=1000.0, **over):
        lim = Limits.from_dict(dict(BASE, **over))
        a = CapitalAccount(lim, SimBroker(0.0), self.d / "capital.jsonl", self.d / "state", approval=None, mode="replay")
        a.deposit(deposit, "2026-01-01T00:00:00Z")
        return a


class TestLimitsAndApproval(Tmp):
    def write(self, limits, approval=None):
        lp = self.d / "limits.json"
        lp.write_text(json.dumps(limits))
        ap = self.d / "approvals"
        ap.mkdir(exist_ok=True)
        if approval:
            (ap / "a.json").write_text(json.dumps(approval))
        return lp, ap

    def test_unapproved_limits_refused(self):
        lp, ap = self.write(BASE)
        with self.assertRaises(LimitsNotApproved):
            load_approved(lp, ap)

    def test_approval_must_match_exact_file(self):
        lp, ap = self.write(BASE)
        ok = {"environment": "paper", "limits_sha256": file_sha256(lp), "approved_by": "Matt", "approved_at": "2026-12-08T00:00:00Z"}
        (ap / "a.json").write_text(json.dumps(ok))
        lim, appr = load_approved(lp, ap)
        self.assertEqual(lim.max_account_equity_usd, 1000)
        lp.write_text(json.dumps(dict(BASE, max_account_equity_usd=5000)))   # raise the cap
        with self.assertRaises(LimitsNotApproved):
            load_approved(lp, ap)

    def test_live_environment_refused_everywhere(self):
        lp, ap = self.write(dict(BASE, environment="live"))
        with self.assertRaises(LiveExecutionDisabled):
            load_approved(lp, ap)
        with self.assertRaises(LiveExecutionDisabled):
            make_broker("live", 1000)

    def test_leverage_and_shorts_are_invalid_limits(self):
        for bad in ({"max_gross_exposure_frac": 1.5}, {"long_only": False}, {"max_position_frac": 0}):
            with self.assertRaises(ValueError):
                Limits.from_dict(dict(BASE, **bad))

    def test_operating_needs_approval(self):
        lim = Limits.from_dict(BASE)
        with self.assertRaises(PermissionError):
            CapitalAccount(lim, SimBroker(0), self.d / "l.jsonl", self.d / "s", approval=None, mode="operate")

    def test_shipped_limits_are_valid_and_unapproved(self):
        Limits.from_dict(json.loads((ROOT / "config" / "capital" / "limits.json").read_text()))
        with self.assertRaises(LimitsNotApproved):
            load_approved()


class TestSizingAndChecks(Tmp):
    P = {"BTC": 100.0, "ETH": 10.0}

    def test_position_and_gross_caps(self):
        a = self.acct()
        a.step("2026-01-01T23:59:59Z", {"BTC": 1.0, "ETH": 0.8}, self.P, self.P, {})
        pos = a.book.positions()
        self.assertLessEqual(pos["BTC"] * 100, 500 + 1e-6)          # 50% cap
        self.assertLessEqual(pos["BTC"] * 100 + pos["ETH"] * 10, 1000 + 1e-6)

    def test_capital_at_risk_is_capped(self):
        a = self.acct(deposit=5000.0)
        a.step("2026-01-01T23:59:59Z", {"BTC": 0.5}, self.P, self.P, {})
        self.assertLessEqual(a.book.positions()["BTC"] * 100, 400 + 1e-6)  # $1,000 cap x 0.5, then $400 order cap
        self.assertGreater(a.book.cash, 4500)

    def test_order_clip_turnover_and_count(self):
        a = self.acct(max_orders_per_day=1)
        a.step("2026-01-01T23:59:59Z", {"BTC": 0.5, "ETH": 0.5}, self.P, self.P, {})
        kinds = [r["kind"] for r in a.ledger.records()]
        self.assertIn("order_clipped", kinds)
        self.assertIn("order_rejected", kinds)
        self.assertEqual(len(a.broker.fills()), 1)

    def test_shorts_and_disallowed_symbols_rejected(self):
        a = self.acct(allowed_symbols=["BTC"])
        a.step("2026-01-01T23:59:59Z", {"BTC": -0.5, "ETH": 0.3}, self.P, self.P, {})
        self.assertEqual(a.book.positions(), {})
        reasons = {r["payload"]["reason"] for r in a.ledger.records() if r["kind"] == "target_adjusted"}
        self.assertEqual(reasons, {"short_not_allowed", "symbol_not_allowed"})


class TestKillSwitch(Tmp):
    def test_manual_halt_file_and_human_resume(self):
        a = self.acct()
        (self.d / "state" / HALT_FILE_NAME).write_text("stop")
        r = a.step("2026-01-01T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        self.assertEqual(r["halted"], "manual_halt_file")
        self.assertEqual(a.broker.fills(), [])
        with self.assertRaises(PermissionError):                       # wrong seq
            a.resume({"resume_halt_seq": -1, "approved_by": "Matt"}, "2026-01-02T00:00:00Z")
        with self.assertRaises(PermissionError):                       # HALT file still there
            a.resume({"resume_halt_seq": a.halted["seq"], "approved_by": "Matt"}, "2026-01-02T00:00:00Z")
        (self.d / "state" / HALT_FILE_NAME).unlink()
        a.resume({"resume_halt_seq": a.halted["seq"], "approved_by": "Matt"}, "2026-01-02T00:00:00Z")
        r = a.step("2026-01-02T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        self.assertIsNone(r["halted"])
        self.assertEqual(len(a.broker.fills()), 1)

    def test_drawdown_halts_before_trading(self):
        a = self.acct(max_daily_loss_frac=0.99)
        a.step("2026-01-01T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        a.step("2026-01-02T23:59:59Z", {"BTC": 0.5}, {"BTC": 30.0}, {"BTC": 30.0}, {})   # -70% on half
        self.assertEqual(a.halted["reason"], "max_drawdown")
        n = len(a.broker.fills())
        a.step("2026-01-03T23:59:59Z", {"BTC": 0.0}, {"BTC": 30.0}, {"BTC": 30.0}, {})
        self.assertEqual(len(a.broker.fills()), n)                     # halted: nothing traded

    def test_daily_loss_vs_previous_close(self):
        a = self.acct(max_drawdown_frac=0.99)
        a.step("2026-01-01T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        a.step("2026-01-02T23:59:59Z", {"BTC": 0.5}, {"BTC": 70.0}, {"BTC": 70.0}, {})    # -15% of equity
        self.assertEqual(a.halted["reason"], "max_daily_loss")

    def test_emergency_flatten_works_while_halted(self):
        a = self.acct()
        a.step("2026-01-01T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        a.halt("manual", "2026-01-02T00:00:00Z")
        a.emergency_flatten("2026-01-02T01:00:00Z", {"BTC": 100.0}, {})
        self.assertEqual(a.book.positions(), {})


class TestReconciliationAndLedger(Tmp):
    def test_break_halts(self):
        a = self.acct()
        a.step("2026-01-01T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        a.broker._pos["BTC"] -= 0.5                                    # broker record diverges
        r = a.step("2026-01-02T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        self.assertEqual(r["halted"], "reconciliation_break")

    def test_idempotent_client_ids_and_ledger_chain(self):
        b = SimBroker(1000)
        o = Order("2026-01-01-BTC-buy", "BTC", "buy", 1, 100)
        self.assertIsNotNone(b.submit(o, 100, 0, "t"))
        self.assertIsNone(b.submit(o, 100, 0, "t"))
        a = self.acct()
        a.step("2026-01-01T23:59:59Z", {"BTC": 0.5}, {"BTC": 100.0}, {"BTC": 100.0}, {})
        self.assertTrue(verify(self.d / "capital.jsonl")["ok"])


class TestAccounting(unittest.TestCase):
    def test_fifo_realized_unrealized_and_term(self):
        bk = Book()
        bk.deposit(1000, "2024-01-01T00:00:00Z")
        bk.apply(Fill("F1", "c1", "X", "buy", 1, 100, 0, "2024-01-01T00:00:00Z"))
        bk.apply(Fill("F2", "c2", "X", "buy", 1, 200, 0, "2025-06-01T00:00:00Z"))
        bk.apply(Fill("F3", "c3", "X", "sell", 1.5, 300, 0, "2025-07-01T00:00:00Z"))
        self.assertAlmostEqual(bk.realized(), 200 + 50)
        self.assertEqual([c["term"] for c in bk.closed], ["long", "short"])
        self.assertAlmostEqual(bk.unrealized({"X": 250}), 0.5 * 50)
        self.assertAlmostEqual(bk.equity({"X": 250}), 1000 - 300 + 450 + 125)
        with tempfile.TemporaryDirectory() as t:
            info = bk.export(Path(t))
            rows = list(csv.DictReader((Path(t) / "tax_lots.csv").read_text().splitlines()))
            self.assertEqual(rows[0]["date_acquired"], "2024-01-01")
            self.assertEqual(info["realized_by_term"], {"short": 50.0, "long": 200.0})
            tx = list(csv.DictReader((Path(t) / "transactions.csv").read_text().splitlines()))
            self.assertEqual([r["type"] for r in tx], ["deposit", "trade", "trade", "trade"])

    def test_cannot_sell_more_than_held(self):
        bk = Book()
        with self.assertRaises(ValueError):
            bk.apply(Fill("F1", "c", "X", "sell", 1, 100, 0, "2024-01-01T00:00:00Z"))


class TestNoLivePath(unittest.TestCase):
    def test_capital_package_has_no_network_or_live_adapter(self):
        """Network code is allowed in exactly one module, the Alpaca PAPER adapter, and that module
        may only name the paper trading host and the market-data host."""
        import re
        text = (ROOT / "sharpstack" / "capital" / "alpaca.py").read_text()
        hosts = set(re.findall(r"https://([A-Za-z0-9.-]+)", text))
        self.assertEqual(hosts, {"paper-api.alpaca.markets", "data.alpaca.markets"})
        for bad in ("wallets", "transfers", "/ach", "configurations", "withdraw", "journals"):
            self.assertNotIn(bad, text.lower().replace("no transfers, no wallets", ""))
        for p in (ROOT / "sharpstack" / "capital").glob("*.py"):
            if p.name == "alpaca.py":
                continue
            tree = ast.parse(p.read_text())
            mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
            mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            self.assertFalse(mods & {"urllib", "urllib.request", "http", "http.client", "socket", "ssl", "requests"}, p.name)
            classes = [n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
            self.assertFalse([c for c in classes if "Live" in c and not c.endswith("Disabled")], p.name)

    def test_strategies_cannot_move_money(self):
        text = (ROOT / "sharpstack" / "strategies.py").read_text()
        self.assertNotIn("deposit", text)
        self.assertNotIn("capital", text)


if __name__ == "__main__":
    unittest.main()

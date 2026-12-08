"""Alpaca PAPER adapter and the operational lifecycle, against a fake Alpaca (offline)."""

import datetime as dt
import inspect
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from sharpstack import operate
from sharpstack.capital.account import HALT_FILE_NAME, CapitalAccount
from sharpstack.capital.alpaca import PAPER_HOST, AlpacaPaperBroker, NotPaper, PaperCredentials
from sharpstack.capital.limits import file_sha256
from sharpstack.ledger import verify

CONF = {"strategies": [{"family": "tsmom_btc", "params": {"sma": 50}, "capital_share": 1.0, "internal_id": "x"}],
        "symbol_map": {"BTCUSDT": "BTC/USD"}, "alpaca_symbols": ["BTC/USD"], "protective_stop_frac": 0.15,
        "flatten_on_halt": ["max_drawdown", "max_daily_loss"]}
LIMITS = {"version": 1, "environment": "paper", "max_account_equity_usd": 1000, "max_gross_exposure_frac": 1.0,
          "max_position_frac": 1.0, "max_order_notional_usd": 1100, "max_daily_turnover_frac": 2.0,
          "max_daily_loss_frac": 0.5, "max_drawdown_frac": 0.5, "max_orders_per_day": 6,
          "allowed_symbols": ["BTC/USD"], "reconcile_tolerance_usd": 1.0, "long_only": True}


class FakeAlpaca:
    def __init__(self, cash=1000.0, account_number="PA1234567", mid=100.0):
        self.cash, self.acct_no, self.mid = cash, account_number, mid
        self.pos, self.orders, self.acts, self.calls = {}, [], [], []
        self.n = 0

    def __call__(self, method, url, body, headers):
        u = urlsplit(url)
        self.calls.append((method, u.netloc, u.path))
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/v2/account":
            return 200, {"account_number": self.acct_no, "cash": str(self.cash), "status": "ACTIVE"}
        if u.path.startswith("/v2/assets/"):
            return 200, {"symbol": "BTC/USD", "tradable": True, "min_order_size": "0.0001", "min_trade_increment": "0.000000001"}
        if u.path == "/v2/positions":
            return 200, [{"symbol": "BTCUSD", "qty": str(q_)} for s, q_ in self.pos.items() if q_ > 1e-12]
        if u.path == "/v2/orders" and method == "POST":
            if any(o["client_order_id"] == body["client_order_id"] for o in self.orders):
                return 422, {"message": "client_order_id must be unique"}
            self.n += 1
            oid = f"o{self.n}"
            self.orders.append({"id": oid, "client_order_id": body["client_order_id"], "status": "filled"})
            qty = float(body["qty"])
            px = self.mid * (1.0005 if body["side"] == "buy" else 0.9995)
            if body["side"] == "sell":
                qty = min(qty, self.pos.get("BTC/USD", 0))
            self.pos["BTC/USD"] = self.pos.get("BTC/USD", 0) + (qty if body["side"] == "buy" else -qty)
            self.cash += -qty * px if body["side"] == "buy" else qty * px
            self.acts.append({"id": f"a{self.n}", "order_id": oid, "symbol": "BTC/USD", "side": body["side"],
                              "qty": str(qty), "price": str(px), "transaction_time": "2026-12-08T10:00:00Z"})
            return 200, {"id": oid, "client_order_id": body["client_order_id"]}
        if u.path == "/v2/orders":
            return 200, [] if q.get("status") == "open" else self.orders
        if u.path == "/v2/account/activities/FILL":
            return 200, self.acts
        if u.path == "/v2/account/activities/CFEE":
            return 200, []
        if u.path.endswith("/latest/quotes"):
            return 200, {"quotes": {"BTC/USD": {"bp": self.mid * 0.9999, "ap": self.mid * 1.0001}}}
        return 404, {"message": "not found"}


class StubView:
    def __init__(self, closes):
        self.c = closes

    def closes(self, sym, n):
        return self.c[-n:] if len(self.c) >= n else None


class StubPanel:
    def __init__(self, closes, date):
        self.c, self.dates = closes, [date]

    def view(self, i):
        return StubView(self.c)


def up(n=60):
    return [100.0 + i for i in range(n)]          # last close above SMA50: long


def down(n=60):
    return [200.0 - i for i in range(n)]          # below SMA50: flat


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = Path(self.t.name)
        self.lp = self.d / "limits.json"
        self.lp.write_text(json.dumps(LIMITS))
        self.ap = self.d / "approvals"
        self.ap.mkdir()
        (self.ap / "a.json").write_text(json.dumps({"environment": "paper", "limits_sha256": file_sha256(self.lp),
                                                    "approved_by": "Matt", "approved_at": "2026-12-08T00:00:00Z"}))
        self.fake = FakeAlpaca()
        self.creds = PaperCredentials("PKTEST", "x")

    def tearDown(self):
        self.t.cleanup()

    def broker(self):
        return AlpacaPaperBroker(self.creds, ["BTC/USD"], transport=self.fake)

    def init(self):
        from sharpstack.capital.limits import load_approved
        lim, appr = load_approved(self.lp, self.ap)
        a = CapitalAccount(lim, self.broker(), self.d / "bp.jsonl", self.d / "state", approval=appr)
        a.deposit(1000.0, "2026-12-08T00:00:00Z", {"type": "deposit", "amount": 1000.0, "approved_by": "Matt"})

    def run_step(self, closes, date, hour):
        now = dt.datetime.fromisoformat(date).replace(hour=hour, tzinfo=dt.timezone.utc) + dt.timedelta(days=1)
        return operate.step(self.broker(), StubPanel(closes, date), now,
                            CONF, self.lp, self.ap, self.d / "bp.jsonl", self.d / "state", self.d / "reports")


class TestGuards(Base):
    def test_live_prefix_refused(self):
        with self.assertRaises(NotPaper):
            AlpacaPaperBroker(PaperCredentials("AKLIVE", "x"), ["BTC/USD"], transport=self.fake)

    def test_non_paper_account_refused(self):
        with self.assertRaises(NotPaper):
            AlpacaPaperBroker(self.creds, ["BTC/USD"], transport=FakeAlpaca(account_number="123"))

    def test_host_is_not_configurable_and_paths_are_allowlisted(self):
        self.assertNotIn("host", inspect.signature(AlpacaPaperBroker.__init__).parameters)
        b = self.broker()
        with self.assertRaises(NotPaper):
            b._req("POST", PAPER_HOST, "/v2/wallets/transfers")
        with self.assertRaises(NotPaper):
            b._req("GET", "https://api.alpaca.markets", "/v2/account")
        self.assertTrue(all(h in ("paper-api.alpaca.markets", "data.alpaca.markets") for _, h, _ in self.fake.calls))

    def test_credentials_never_printed(self):
        self.assertNotIn("x", repr(PaperCredentials("PKABCDEFG", "x")).replace("key_id", ""))


class TestLifecycle(Base):
    def test_full_cycle(self):
        self.init()
        r = self.run_step(up(), "2026-12-07", 3)                 # new close, long signal
        self.assertTrue(r["new_decision"])
        self.assertEqual(r["step"]["fills"], 1)
        self.assertTrue(r["step"]["reconciled"])
        self.assertAlmostEqual(self.fake.pos["BTC/USD"] * 100, 1000, delta=2)
        r = self.run_step(up(), "2026-12-07", 7)                 # same close: monitor only
        self.assertFalse(r["new_decision"])
        self.assertEqual(len(self.fake.orders), 1)
        self.fake.mid = 80.0                                     # -20%: protective stop
        r = self.run_step(up(), "2026-12-07", 11)
        self.assertEqual(r["exits"], ["BTC/USD"])
        self.assertAlmostEqual(self.fake.pos["BTC/USD"], 0, places=6)
        r = self.run_step(up(), "2026-12-08", 15)                # signal still long: no re-entry
        self.assertTrue(r["new_decision"])
        self.assertAlmostEqual(self.fake.pos["BTC/USD"], 0, places=6)
        r = self.run_step(down(), "2026-12-09", 19)              # signal flat: stop resets
        r = self.run_step(up(), "2026-12-10", 23)                # long again: re-entry
        self.assertGreater(self.fake.pos["BTC/USD"], 0)
        self.assertTrue(verify(self.d / "bp.jsonl")["ok"])
        self.assertTrue((self.d / "reports" / "latest.json").exists())

    def test_state_restored_from_ledger(self):
        self.init()
        self.run_step(up(), "2026-12-07", 3)
        from sharpstack.capital.limits import load_approved
        lim, appr = load_approved(self.lp, self.ap)
        a = CapitalAccount(lim, self.broker(), self.d / "bp.jsonl", self.d / "state", approval=appr)
        self.assertAlmostEqual(a.book.positions()["BTC/USD"], self.fake.pos["BTC/USD"])
        self.assertEqual(a.net_contributions, 1000.0)

    def test_reconciliation_break_halts_without_flatten(self):
        self.init()
        self.run_step(up(), "2026-12-07", 3)
        self.fake.pos["BTC/USD"] += 1.0                          # someone traded outside SharpStack
        n = len(self.fake.orders)
        r = self.run_step(up(), "2026-12-08", 7)
        self.assertEqual(r["monitor"]["halted"], "reconciliation_break")
        self.assertEqual(len(self.fake.orders), n)

    def test_drawdown_halt_flattens(self):
        self.init()
        self.run_step(up(), "2026-12-07", 3)
        self.fake.mid = 45.0
        r = self.run_step(up(), "2026-12-07", 7)
        self.assertEqual(r["monitor"]["halted"], "max_drawdown")
        self.assertAlmostEqual(self.fake.pos["BTC/USD"], 0, places=6)

    def test_halt_file_stops_orders(self):
        self.init()
        (self.d / "state").mkdir(exist_ok=True)
        (self.d / "state" / HALT_FILE_NAME).write_text("stop")
        self.run_step(up(), "2026-12-07", 3)
        self.assertEqual(self.fake.orders, [])

    def test_operate_needs_approved_limits(self):
        (self.ap / "a.json").unlink()
        with self.assertRaises(Exception):
            self.run_step(up(), "2026-12-07", 3)


class TestCapitalPolicy(Base):
    def test_no_replenishment_below_water(self):
        self.init()
        self.run_step(up(), "2026-12-07", 3)
        self.fake.mid = 70.0
        self.run_step(up(), "2026-12-07", 7)
        from sharpstack.capital.limits import load_approved
        lim, appr = load_approved(self.lp, self.ap)
        a = CapitalAccount(lim, self.broker(), self.d / "bp.jsonl", self.d / "state", approval=appr)
        with self.assertRaises(PermissionError):
            a.deposit(500.0, "2026-12-09T00:00:00Z", {"type": "deposit", "amount": 500.0, "approved_by": "Matt"})
        with self.assertRaises(PermissionError):
            a.deposit(500.0, "2026-12-09T00:00:00Z", None)

    def test_cooling_off_after_loss_halt(self):
        self.init()
        self.run_step(up(), "2026-12-07", 3)
        self.fake.mid = 45.0
        self.run_step(up(), "2026-12-07", 7)                     # drawdown halt + flatten
        from sharpstack.capital.limits import load_approved
        lim, appr = load_approved(self.lp, self.ap)
        a = CapitalAccount(lim, self.broker(), self.d / "bp.jsonl", self.d / "state", approval=appr)
        a.halted = None                                           # even after a resume
        a.last_equity = a.net_contributions + 1                   # and even if not below water
        with self.assertRaises(PermissionError):
            a.deposit(100.0, "2026-12-20T00:00:00Z", {"type": "deposit", "amount": 100.0, "approved_by": "Matt"})

    def test_only_cli_calls_deposit(self):
        import ast
        root = Path(__file__).resolve().parent.parent / "sharpstack"
        callers = set()
        for p in root.rglob("*.py"):
            for n in ast.walk(ast.parse(p.read_text())):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "deposit":
                    callers.add(p.relative_to(root).as_posix())
        self.assertTrue(callers <= {"__main__.py", "capital/account.py", "capital/replay.py"}, callers)


if __name__ == "__main__":
    unittest.main()

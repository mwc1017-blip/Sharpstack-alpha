"""Venue-independent simulated execution and the Solana collectors (offline fixtures)."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from sharpstack.capital.account import CapitalAccount
from sharpstack.capital.limits import Limits
from sharpstack.collect import run
from sharpstack.collect.net import Net
from sharpstack.collect.store import Store
from sharpstack.venues.pricing import USDC, BookPricer, JupiterPricer, walk_book
from sharpstack.venues.quotesim import QuoteSimBroker

MINT = "M" * 43
LIM = {"version": 1, "environment": "paper", "max_account_equity_usd": 1000, "max_gross_exposure_frac": 1.0,
       "max_position_frac": 0.5, "max_order_notional_usd": 500, "max_daily_turnover_frac": 2.0,
       "max_daily_loss_frac": 0.5, "max_drawdown_frac": 0.5, "max_orders_per_day": 10,
       "allowed_symbols": [], "reconcile_tolerance_usd": 0.01, "long_only": True}


def jup_opener(price_usd=0.001, decimals=6, route=True):
    """Fake Jupiter: token trades at price_usd; USDC has 6 decimals."""
    def op(url, body, headers):
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert "taker" not in q
        if not route:
            return 200, json.dumps({"errorMessage": "No routes found"}).encode()
        amt = int(q["amount"])
        if q["inputMint"] == USDC:
            out = int(amt / 1e6 / price_usd * 10 ** decimals * 0.99)     # 1% impact+fee
        else:
            out = int(amt / 10 ** decimals * price_usd * 1e6 * 0.99)
        return 200, json.dumps({"inAmount": str(amt), "outAmount": str(out), "priceImpact": -0.5,
                                "feeBps": 10, "router": "metis", "transaction": None}).encode()
    return op


def net_with(op):
    return Net(opener=op, clock=lambda: 0.0, sleep=lambda s: None)


class TestPricing(unittest.TestCase):
    def test_walk_book(self):
        avg, filled = walk_book([[100, 1], [101, 1], [103, 5]], 2.5)
        self.assertAlmostEqual(filled, 2.5)
        self.assertAlmostEqual(avg, (100 + 101 + 0.5 * 103) / 2.5)
        avg, filled = walk_book([[100, 1]], 3)
        self.assertEqual(filled, 1)

    def test_book_pricer_costs_and_partial(self):
        p = BookPricer(lambda s: {"asks": [[100, 1]], "bids": [[99, 1]]}, taker_fee_bps=60, latency_bps=5)
        f = p("BTC-USD", "buy", 2)
        self.assertEqual((f.ok, f.qty, f.reason), (True, 1, "partial"))
        self.assertAlmostEqual(f.price, 100 * 1.0065)
        self.assertFalse(BookPricer(lambda s: {}, 60)("X", "buy", 1).ok)

    def test_jupiter_round_trip_loses_costs(self):
        jp = JupiterPricer(net_with(jup_opener()), decimals=lambda m: 6, tx_cost_usd=0.05, haircut_bps=50)
        b = jp(MINT, "buy", 0, usd=100)
        self.assertTrue(b.ok)
        s = jp(MINT, "sell", b.qty)
        self.assertLess(s.qty * s.price, 100 * 0.98)          # 2x1% route cost + haircut + tx fees

    def test_no_route_is_a_failed_fill(self):
        jp = JupiterPricer(net_with(jup_opener(route=False)), decimals=lambda m: 6)
        self.assertFalse(jp(MINT, "sell", 1000).ok)


class TestQuoteSimWithCapitalAccount(unittest.TestCase):
    def test_reconciles_and_accounts(self):
        with tempfile.TemporaryDirectory() as t:
            jp = JupiterPricer(net_with(jup_opener()), decimals=lambda m: 6)
            br = QuoteSimBroker(pricer=jp, venue="jupiter")
            a = CapitalAccount(Limits.from_dict(LIM), br, Path(t) / "l.jsonl", Path(t) / "s", approval=None, mode="replay")
            a.deposit(1000.0, "2026-12-08T00:00:00Z")
            r = a.step("2026-12-08T01:00:00Z", {MINT: 0.2}, {MINT: 0.001}, {MINT: 0.001}, {})
            self.assertEqual(r["fills"], 1)
            self.assertTrue(r["reconciled"])
            r = a.step("2026-12-09T01:00:00Z", {}, {MINT: 0.001}, {MINT: 0.001}, {})
            self.assertTrue(r["reconciled"])
            self.assertLess(a.book.realized(), 0)               # round trip pays costs
            self.assertEqual(len(br.quotes), 2)


class SolanaFake:
    """GeckoTerminal + RPC + Jupiter fixture for the collector pipeline."""
    def __init__(self):
        self.jup = jup_opener()

    def __call__(self, url, body, headers):
        if "geckoterminal" in url:
            pools = [{"id": "solana_P", "attributes": {"address": "P1", "reserve_in_usd": "25000",
                      "pool_created_at": "2026-12-08T00:00:00Z"},
                      "relationships": {"base_token": {"data": {"id": f"solana_{MINT}"}}, "dex": {"data": {"id": "pumpswap"}}}}]
            return 200, json.dumps({"data": pools}).encode()
        if "api.jup.ag/swap" in url:
            return self.jup(url, body, headers)
        if body:
            m = json.loads(body)["method"]
            if m == "getAccountInfo":
                return 200, json.dumps({"result": {"value": {"data": {"parsed": {"info": {"decimals": 6, "mintAuthority": None}}}}}}).encode()
            if m == "getTokenLargestAccounts":
                return 200, json.dumps({"result": {"value": [{"address": "T1"}, {"address": "T2"}]}}).encode()
            if m == "getMultipleAccounts":
                return 200, json.dumps({"result": {"value": [{"data": {"parsed": {"info": {"owner": "OWN1"}}}},
                                                              {"data": {"parsed": {"info": {"owner": "OWN2"}}}}]}}).encode()
            if m == "getSignaturesForAddress":
                return 200, json.dumps({"result": [{"signature": "s2"}, {"signature": "s1"}]}).encode()
            if m == "getTransaction":
                return 200, json.dumps({"result": {"transaction": {"message": {"accountKeys": [{"pubkey": "CREATOR"}]}}}}).encode()
        return 200, b"{}"


class TestSolanaCollectors(unittest.TestCase):
    def test_shadow_entries_exits_and_wallets(self):
        with tempfile.TemporaryDirectory() as t:
            store = Store(Path(t))
            t0 = dt.datetime.now(dt.timezone.utc)      # entry times are real observation times
            s = run(store=store, net=net_with(SolanaFake()), now=t0)
            self.assertNotIn("failed", s["sources"]["jupiter_shadow"])
            entries = store.read_state("e4_entries.jsonl")
            self.assertEqual([e["mint"] for e in entries], [MINT])
            self.assertTrue(entries[0]["ok"])
            watch = store.read_state("wallet_watch.jsonl")
            self.assertEqual(watch[0]["creator"], "CREATOR")
            self.assertEqual(watch[0]["wallets"], ["CREATOR", "OWN1", "OWN2"])
            run(store=store, net=net_with(SolanaFake()), now=t0 + dt.timedelta(hours=25))
            exits = store.read_state("e4_exits.jsonl")
            self.assertEqual([(x["mint"], x["horizon_h"], x["ok"]) for x in exits], [(MINT, 24, True)])
            self.assertEqual(len(store.read_state("wallet_followups.jsonl")), 1)
            run(store=store, net=net_with(SolanaFake()), now=t0 + dt.timedelta(hours=27))
            self.assertEqual(len(store.read_state("e4_exits.jsonl")), 1)   # no duplicate exit
            self.assertEqual(len(store.read_state("e4_entries.jsonl")), 1)  # no duplicate entry


if __name__ == "__main__":
    unittest.main()


class CoverageAndOutcomes(unittest.TestCase):
    def test_launch_coverage(self):
        from sharpstack.collect.sources import launch_coverage
        pools = [{"pool_created_at": f"2026-12-08T10:00:{s:02d}Z"} for s in range(0, 60, 3)]  # 20 pools in 57 s
        c = launch_coverage(pools, 2.0)
        self.assertEqual(c["pools"], 20)
        self.assertAlmostEqual(c["est_pools_per_hour"], 19 / 57 * 3600, places=0)
        self.assertLess(c["est_coverage"], 0.01)
        self.assertIsNone(launch_coverage(pools[:1], 2.0)["est_coverage"])

    def test_every_token_gets_an_outcome(self):
        import datetime as dt
        from sharpstack.collect.sources import e4_outcomes
        now = dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc)
        seen = {m: {"reserve_usd_at_first_sight": r} for m, r in
                [("small", 500), ("capped", 50_000), ("noq", 20_000), ("dead", 20_000), ("ok", 20_000), ("new", 20_000)]}
        entries = [{"mint": "noq", "ok": False, "at": "2026-12-01T00:00:00Z", "usd": 100},
                   {"mint": "dead", "ok": True, "at": "2026-12-01T00:00:00Z", "usd": 100},
                   {"mint": "ok", "ok": True, "at": "2026-12-01T00:00:00Z", "usd": 100},
                   {"mint": "new", "ok": True, "at": "2026-12-19T12:00:00Z", "usd": 100}]
        exits = [{"mint": "dead", "horizon_h": 24, "ok": False},
                 {"mint": "ok", "horizon_h": 24, "ok": True, "usd_out_raw": "80000000"}]
        o = e4_outcomes(seen, entries, exits, now)
        d = o[24]
        self.assertEqual((d["below_reserve"], d["not_entered_cap"], d["entry_no_quote"], d["exit_no_route"],
                          d["exit_ok"], d["pending"]), (1, 1, 1, 1, 1, 1))
        self.assertEqual([round(x, 9) for x in sorted(d["returns"])], [-1.0, -0.2])
        self.assertEqual(o[168]["exit_backlog"], 2)  # due, not yet quoted: counted, not dropped
        total = sum(v for k, v in d.items() if k != "returns")
        self.assertEqual(total, len(seen))

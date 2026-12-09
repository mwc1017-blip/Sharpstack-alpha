"""Unit tests. These use small SYNTHETIC panels only to test mechanics; no result in
reports/ comes from synthetic data."""

import datetime as dt
import json
import math
import random
import tempfile
import unittest
from pathlib import Path

from sharpstack import stats
from sharpstack.costs import CostModel
from sharpstack.engine import Portfolio, RiskLimits
from sharpstack.ledger import Ledger, verify
from sharpstack.market import LookAheadError, Panel
from sharpstack.strategies import HoldBTC, Strategy, XSMomentum


def synth(n_days=200, syms=("BTCUSDT", "AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT"),
          seed=1, start="2022-01-01", qv=5e8, overrides=None):
    rng = random.Random(seed)
    d0 = dt.date.fromisoformat(start)
    raw = {}
    for s in syms:
        px, rows = 100.0, []
        for i in range(n_days):
            o = px
            px *= math.exp(rng.gauss(0.0005, 0.03))
            rows.append({"date": (d0 + dt.timedelta(days=i)).isoformat(), "open": o, "high": max(o, px) * 1.01,
                         "low": min(o, px) * 0.99, "close": px, "volume": 1.0, "quote_volume": qv, "trades": 1000})
        raw[s] = rows
    for (s, i), patch in (overrides or {}).items():
        raw[s][i].update(patch)
    return raw


class TestLedger(unittest.TestCase):
    def test_chain_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "l.jsonl"
            L = Ledger(p)
            for i in range(5):
                L.append("signal", {"i": i})
            self.assertTrue(verify(p)["ok"])
            # reopen continues the chain
            Ledger(p).append("signal", {"i": 5})
            self.assertEqual(verify(p)["records"], 6)
            lines = p.read_text().splitlines()
            rec = json.loads(lines[2]); rec["payload"]["i"] = 99
            lines[2] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
            p.write_text("\n".join(lines) + "\n")
            r = verify(p)
            self.assertFalse(r["ok"]); self.assertEqual(r["first_bad_seq"], 3)

    def test_deleted_line_detected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "l.jsonl"
            L = Ledger(p)
            for i in range(4):
                L.append("x", {"i": i})
            lines = p.read_text().splitlines()
            p.write_text("\n".join(lines[:1] + lines[2:]) + "\n")
            self.assertFalse(verify(p)["ok"])


class TestLookAhead(unittest.TestCase):
    def test_view_refuses_future(self):
        p = Panel(synth())
        v = p.view(50)
        with self.assertRaises(LookAheadError):
            v.close("BTCUSDT", lag=-1)

    def test_decisions_independent_of_future(self):
        """Perturb every bar after day k: all signals dated <= k must be identical."""
        k = 120
        a = synth(seed=3)
        b = json.loads(json.dumps(a))
        rng = random.Random(9)
        for s in b:
            for i in range(k + 1, len(b[s])):
                f = math.exp(rng.gauss(0, 0.2))
                for f_ in ("open", "high", "low", "close"):
                    b[s][i][f_] *= f
        sig = lambda raw: [e for e in Portfolio(Panel(raw, min_history=30), XSMomentum(params={"lookback": 14, "k": 2, "trend_filter": False}, rebalance_every=7),
                                                limits=RiskLimits(min_adv=0)).run(40, 199).events
                           if e["kind"] == "signal" and e["date"] <= a["BTCUSDT"][k]["date"]]
        sa, sb = sig(a), sig(b)
        self.assertTrue(sa)
        self.assertEqual(sa, sb)


class TestExecution(unittest.TestCase):
    def test_fill_at_next_open_with_costs(self):
        raw = synth()
        p = Panel(raw)
        pf = Portfolio(p, HoldBTC(params={}), CostModel(), RiskLimits(kill_dd=None))
        res = pf.run(100, 102)
        fills = [e for e in res.events if e["kind"] == "fill"]
        self.assertEqual(fills[0]["date"], p.dates[101])  # decided at close 100, filled at open 101
        open101 = raw["BTCUSDT"][101]["open"]
        self.assertAlmostEqual(fills[0]["px"], open101 * (1 + fills[0]["cost_bps"] / 1e4), delta=open101 * 1e-6)  # cost_bps is rounded in the event
        self.assertGreater(fills[0]["cost_bps"], 10.0)  # at least the fee

    def test_execution_delay_daily_strategy(self):
        # regression: with exec_delay, a strategy that decides every day never got filled
        p = Panel(synth())
        res = Portfolio(p, HoldBTC(params={}), limits=RiskLimits(kill_dd=None), exec_delay=1).run(100, 110)
        fills = [e for e in res.events if e["kind"] == "fill"]
        self.assertEqual(fills[0]["date"], p.dates[102])

    def test_cost_model(self):
        c = CostModel()
        self.assertEqual(c.half_spread_bps(2e9), 1.0)
        self.assertEqual(c.half_spread_bps(1e6), 25.0)
        self.assertAlmostEqual(c.clip(1e6, 1e7), 2e5)
        self.assertGreater(c.per_side_bps(1e6, 1e7, 0.05), c.per_side_bps(1e3, 1e7, 0.05))
        self.assertAlmostEqual(CostModel(cost_mult=2).per_side_bps(1e4, 1e9, 0.03), 2 * c.per_side_bps(1e4, 1e9, 0.03))

    def test_btc_benchmark_fully_invested(self):
        # regression: the 35% alt cap was applied to the BTC benchmark in the first research run
        p = Panel(synth())
        res = Portfolio(p, HoldBTC(params={}), limits=RiskLimits(kill_dd=None)).run(100, 120)
        self.assertGreater(res.exposure[-1], 0.97)

    def test_no_leverage(self):
        p = Panel(synth())
        res = Portfolio(p, XSMomentum(params={"lookback": 7, "k": 3, "trend_filter": False}, rebalance_every=7),
                        limits=RiskLimits(min_adv=0)).run(100, 199)
        self.assertTrue(all(x <= 1.0 + 1e-9 for x in res.exposure))

    def test_bad_bar_order_fails_then_retries(self):
        raw = synth(overrides={("BTCUSDT", 101): {"high": 1.0}})  # high < open: inconsistent
        p = Panel(raw)
        res = Portfolio(p, HoldBTC(params={}), limits=RiskLimits(kill_dd=None)).run(100, 103)
        kinds = [(e["kind"], e["date"]) for e in res.events]
        self.assertIn(("order_failed", p.dates[101]), kinds)
        self.assertIn(("fill", p.dates[102]), kinds)

    def test_crash_bar_is_marked_not_hidden(self):
        # regression: a >4x crash (e.g. LUNA 2022-05) was flagged as bad data and the held
        # position stayed marked at the pre-crash price
        raw = synth()
        c = raw["AAAUSDT"][129]["close"]
        raw["AAAUSDT"][130].update(open=c, high=c, low=c * 0.05, close=c * 0.1)
        p = Panel(raw)
        self.assertEqual(p.bars["AAAUSDT"][130].reason, "suspect_jump")

        class HoldAAA(Strategy):
            def targets(self, v, h, s):
                return {"AAAUSDT": 0.5}
        pf = Portfolio(p, HoldAAA(family="t", params={}), limits=RiskLimits(kill_dd=None, min_adv=0))
        res = pf.run(100, 130)
        self.assertLess(res.equity[-1], res.equity[-2] * 0.8)  # ~35-50% of equity in AAA lost 90%

    def test_delisting_forced_exit(self):
        raw = synth()
        raw["AAAUSDT"] = raw["AAAUSDT"][:150]
        p = Panel(raw)

        class HoldAAA(Strategy):
            def targets(self, v, h, s):
                return {"AAAUSDT": 0.5}
        res = Portfolio(p, HoldAAA(family="t", params={}), limits=RiskLimits(kill_dd=None, min_adv=0)).run(100, 160)
        ex = [t for t in res.trades if t["reason"] == "forced_delist_exit"]
        self.assertEqual(len(ex), 1)
        self.assertAlmostEqual(ex[0]["exit_px"], raw["AAAUSDT"][149]["close"] * 0.95, places=6)

    def test_kill_switch(self):
        raw = synth()
        for i in range(110, 200):  # BTC falls 3% a day after day 110
            prev = raw["BTCUSDT"][i - 1]["close"]
            raw["BTCUSDT"][i].update(open=prev, close=prev * 0.97, high=prev, low=prev * 0.97)
        p = Panel(raw)
        res = Portfolio(p, HoldBTC(params={}), limits=RiskLimits(kill_dd=0.30)).run(100, 199)
        self.assertIsNotNone(res.halted_on)
        self.assertEqual(res.final_positions, {})
        self.assertTrue(any(e["kind"] == "kill_switch" for e in res.events))


class TestUniverse(unittest.TestCase):
    def test_point_in_time_listing(self):
        raw = synth()
        raw["NEWUSDT"] = synth(n_days=60, syms=("NEWUSDT",), start="2022-06-10", qv=9e9)["NEWUSDT"]
        p = Panel(raw, min_history=30)
        i_list = p.index["2022-06-10"]
        self.assertNotIn("NEWUSDT", p.universe(i_list + 10))
        self.assertIn("NEWUSDT", p.universe(i_list + 40))

    def test_half_published_trailing_day_is_dropped(self):
        # regression: Binance publishes a day's files over ~1-2h; a run in that window saw the
        # newest day for only some symbols, and the others looked delisted (forced exits)
        raw = synth(n_days=150)
        for s in ("AAAUSDT", "BBBUSDT", "CCCUSDT"):
            raw[s] = raw[s][:-1]                      # 3 of 6 symbols not yet published
        p = Panel(raw)
        self.assertEqual(p.dropped_incomplete, [raw["BTCUSDT"][-1]["date"]])
        self.assertEqual(p.dates[-1], raw["AAAUSDT"][-1]["date"])
        self.assertEqual(p.last["AAAUSDT"], len(p.dates) - 1)  # not treated as delisted

    def test_complete_trailing_day_is_kept(self):
        raw = synth(n_days=150)
        raw["AAAUSDT"] = raw["AAAUSDT"][:-1]          # one real delisting on the last day
        raw = {**raw, **{f"X{i}USDT": synth(n_days=150, syms=(f"X{i}USDT",), seed=i)[f"X{i}USDT"] for i in range(20)}}
        p = Panel(raw)                                # 1 of 26 missing = 3.8% < 5%: day kept
        self.assertEqual(p.dropped_incomplete, [])
        self.assertLess(p.last["AAAUSDT"], len(p.dates) - 1)

    def test_adv_uses_only_past(self):
        raw = synth()
        raw["AAAUSDT"][150]["quote_volume"] = 1e15
        p = Panel(raw)
        self.assertEqual(p.adv("AAAUSDT", 149), p.adv("AAAUSDT", 140))


class TestStats(unittest.TestCase):
    def test_dsr_below_psr(self):
        rng = random.Random(1)
        r = [rng.gauss(0.001, 0.02) for _ in range(800)]
        trials = [stats.sharpe([rng.gauss(0, 0.02) for _ in range(800)], annualize=False) for _ in range(50)]
        self.assertLess(stats.dsr(r, trials), stats.psr(r))

    def test_mc_bar_respects_correlation(self):
        rng = random.Random(3)
        base = [rng.gauss(0, 0.02) for _ in range(600)]
        same = [list(base) for _ in range(20)]                      # 20 identical trials = 1 trial
        indep = [[rng.gauss(0, 0.02) for _ in range(600)] for _ in range(20)]
        self.assertLess(stats.mc_expected_max_sr(same, reps=200), stats.mc_expected_max_sr(indep, reps=200))

    def test_drawdown(self):
        self.assertAlmostEqual(stats.max_drawdown([0.1, -0.5, 0.2]), 0.5)


if __name__ == "__main__":
    unittest.main()

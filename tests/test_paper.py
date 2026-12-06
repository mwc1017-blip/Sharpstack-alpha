"""Forward Validation Engine tests (synthetic data, temp directories)."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from sharpstack import paper
from sharpstack.ledger import verify
from sharpstack.market import Panel
from test_core import synth

UTC = dt.UTC


def at(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=UTC)


class PaperEnv:
    """Points the paper module at a temp dir with a minimal research report."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "reports").mkdir()
        (root / "reports" / "research.json").write_text(json.dumps({"run_id": "test", "families": {}}))
        self.saved = (paper.ROOT, paper.CONF, paper.LEDGER, paper.BOOKS)
        paper.ROOT, paper.CONF = root, root / "paper" / "config.json"
        paper.LEDGER, paper.BOOKS = root / "ledger" / "paper.jsonl", root / "paper" / "books"
        self.raw = synth(n_days=200, start="2027-01-01")
        self.hourly_published_through = None  # last day whose 1h file "exists"

    def panel(self, last_day):
        raw = {s: [r for r in rows if r["date"] <= last_day] for s, rows in self.raw.items()}
        return Panel(raw)

    def hourly(self, sym, day):
        if self.hourly_published_through is None or day > self.hourly_published_through:
            return None
        row = next(r for r in self.raw[sym] if r["date"] == day)
        # each hour opens 1% above the previous: lets a test see exactly which hour filled
        return [{"hour_utc": f"{day}T{h:02d}:00Z", "open": row["open"] * (1.01 ** h), "high": row["high"],
                 "low": row["low"], "close": row["close"], "quote_volume": 1e8, "trades": 100} for h in range(24)]

    def records(self, kind=None):
        recs = [json.loads(x) for x in paper.LEDGER.read_text().splitlines()]
        return [r for r in recs if kind is None or r["kind"] == kind]

    def close(self):
        paper.ROOT, paper.CONF, paper.LEDGER, paper.BOOKS = self.saved
        self.tmp.cleanup()


class TestForward(unittest.TestCase):
    def setUp(self):
        self.env = PaperEnv()
        paper.init(now=at("2027-06-01T03:00:00"))

    def tearDown(self):
        self.env.close()

    def run_at(self, wall, last_day):
        return paper.step(panel=self.env.panel(last_day), now=at(wall), hourly=self.env.hourly)

    def test_fill_is_after_decision_never_before(self):
        self.run_at("2027-06-02T04:30:00", "2027-06-01")           # decides on close 06-01
        dec = [r for r in self.env.records("decision") if r["payload"]["strategy"].startswith("bench_btc_hold")]
        self.assertEqual(len(dec), 1)
        self.assertEqual(self.env.records("fill"), [])            # 1h archive not published yet
        self.env.hourly_published_through = "2027-06-02"
        self.run_at("2027-06-03T04:30:00", "2027-06-02")
        fills = [r["payload"] for r in self.env.records("fill") if r["payload"]["symbol"] == "BTCUSDT"
                 and r["payload"]["strategy"].startswith("bench_btc_hold")]
        self.assertEqual(fills[0]["hour_utc"], "2027-06-02T05:00Z")  # first whole hour after 04:30
        day_open = next(r["open"] for r in self.env.raw["BTCUSDT"] if r["date"] == "2027-06-02")
        self.assertAlmostEqual(fills[0]["ref_px"], day_open * 1.01 ** 5)
        self.assertGreater(fills[0]["px"], fills[0]["ref_px"])      # costs paid on a buy

    def test_retry_is_idempotent(self):
        self.env.hourly_published_through = "2027-06-02"
        self.run_at("2027-06-02T04:30:00", "2027-06-01")
        self.run_at("2027-06-03T04:30:00", "2027-06-02")
        counts = {k: len(self.env.records(k)) for k in ("decision", "fill", "mark")}
        self.run_at("2027-06-03T04:31:00", "2027-06-02")           # workflow retried
        self.run_at("2027-06-03T04:32:00", "2027-06-02")
        self.assertEqual(counts, {k: len(self.env.records(k)) for k in ("decision", "fill", "mark")})
        self.assertTrue(verify(paper.LEDGER)["ok"])

    def test_missed_runs_are_flagged_and_never_traded_late(self):
        self.run_at("2027-06-02T04:30:00", "2027-06-01")
        # no runs on 06-03 and 06-04; a run on 06-05 sees data to 06-04
        self.env.hourly_published_through = "2027-06-04"
        self.run_at("2027-06-05T04:30:00", "2027-06-04")
        missed = {r["payload"]["day"] for r in self.env.records("missed_run")}
        self.assertEqual(missed, {"2027-06-03", "2027-06-04"})
        dm = {(r["payload"]["strategy"][:14], r["payload"]["close_date"]) for r in self.env.records("decision_missed")}
        self.assertIn(("bench_btc_hold", "2027-06-02"), dm)
        # a run long after a close does not decide on it
        n = len(self.env.records("decision"))
        self.run_at("2027-06-09T04:30:00", "2027-06-05")
        self.assertEqual(n, len(self.env.records("decision")))
        self.assertTrue(any(r["payload"]["close_date"] == "2027-06-05" for r in self.env.records("decision_missed")))

    def test_tampered_ledger_refuses(self):
        self.run_at("2027-06-02T04:30:00", "2027-06-01")
        lines = paper.LEDGER.read_text().splitlines()
        rec = json.loads(lines[1]); rec["payload"]["wall_utc"] = "2027-01-01T00:00:00Z"
        lines[1] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
        paper.LEDGER.write_text("\n".join(lines) + "\n")
        with self.assertRaises(SystemExit):
            self.run_at("2027-06-03T04:30:00", "2027-06-02")

    def test_book_cannot_be_refrozen_after_a_decision(self):
        self.run_at("2027-06-02T04:30:00", "2027-06-01")
        with self.assertRaises(SystemExit):
            paper.init(now=at("2027-06-02T05:00:00"), supersede_reason="try")

    def test_supersede_before_first_decision_is_recorded(self):
        paper.init(now=at("2027-06-01T04:00:00"), supersede_reason="engine v2")
        kinds = [r["kind"] for r in self.env.records()]
        self.assertEqual(kinds, ["paper_book_frozen", "paper_book_superseded", "paper_book_frozen"])


if __name__ == "__main__":
    unittest.main()

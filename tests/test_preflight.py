import datetime as dt
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from sharpstack.ledger import Ledger

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts" / "research_task_preflight.py")
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)

NOW = dt.datetime(2026, 12, 13, 8, 0, tzinfo=dt.timezone.utc)


def make(root: Path, run_ts="2026-12-13T06:20:00Z", loop_ts="2026-12-13T06:25:00Z", trials=90,
         good_sha=True, loop_at=None, research=True):
    (root / "ledger").mkdir()
    (root / "reports").mkdir()
    rep = json.dumps({"trials": trials}).encode()
    (root / "reports" / "research.json").write_bytes(rep)
    led = Ledger(root / "ledger" / "research.jsonl")
    if research:
        led.append("run_finished", {"report_sha256": hashlib.sha256(rep).hexdigest() if good_sha else "x"},
                   ts_utc=run_ts)
    led.append("loop_run", {"at": loop_at or loop_ts}, ts_utc=loop_ts)
    (root / "reports" / "research_loop.json").write_text(json.dumps({"at": loop_ts}))


class Preflight(unittest.TestCase):
    def run_case(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            make(Path(d), **kw)
            return pf.check(Path(d), NOW, 30.0, grid_size=90)

    def test_ok(self):
        self.assertEqual(self.run_case(), [])

    def test_clock_alone_is_not_success(self):
        # Scheduled time passed but the loop's last record is from last week.
        f = self.run_case(run_ts="2026-12-06T06:20:00Z", loop_ts="2026-12-06T06:25:00Z")
        self.assertTrue(any("loop_run" in x for x in f))

    def test_loop_without_research(self):
        f = self.run_case(run_ts="2026-12-06T06:20:00Z")
        self.assertTrue(any("research run" in x for x in f))

    def test_report_mismatch(self):
        self.assertTrue(any("report_sha256" in x for x in self.run_case(good_sha=False)))

    def test_missing_trials(self):
        self.assertTrue(any("86 trials" in x for x in self.run_case(trials=86)))

    def test_stale_loop_report(self):
        self.assertTrue(any("research_loop.json" in x for x in self.run_case(loop_at="2026-12-06T06:25:00Z")))

    def test_never_ran(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ledger").mkdir()
            self.assertIn("never completed", pf.check(Path(d), NOW, 30.0, grid_size=90)[0])


if __name__ == "__main__":
    unittest.main()

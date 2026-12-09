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
REPORT = {"trials": 90, "latest_bar": "2026-12-12"}


class Cycle:
    """Writes a synthetic ledger + reports the way research.py and loop.py do."""

    def __init__(self, root: Path):
        self.root = root
        (root / "ledger").mkdir()
        (root / "reports").mkdir()
        self.led = Ledger(root / "ledger" / "research.jsonl")
        self.n = 0

    def research(self, ts, report=REPORT, finish=True):
        self.n += 1
        rid = f"run{self.n}"
        self.led.append("run_started", {"run_id": rid}, ts_utc=ts)
        if finish:
            b = json.dumps(dict(report, run=rid)).encode()
            (self.root / "reports" / "research.json").write_bytes(b)
            self.led.append("run_finished", {"run_id": rid, "report_sha256": hashlib.sha256(b).hexdigest()}, ts_utc=ts)

    def loop(self, ts):
        last = [r for r in self.led.records() if r["kind"] == "run_finished"][-1]
        rep = self.root / "reports" / "research.json"
        self.led.append("loop_run", {"at": ts, "research_run_id": last["payload"]["run_id"],
                                     "research_finished_seq": last["seq"],
                                     "report_sha256": hashlib.sha256(rep.read_bytes()).hexdigest()}, ts_utc=ts)
        (self.root / "reports" / "research_loop.json").write_text(json.dumps({"at": ts}))


class Preflight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = Cycle(Path(self.tmp.name))
        self.c.research("2026-12-06T06:20:00Z")      # last week's complete cycle
        self.c.loop("2026-12-06T06:25:00Z")

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, **kw):
        kw.setdefault("grid_size", 90)
        kw.setdefault("open_prs", [])
        return pf.check(self.c.root, NOW, **kw)

    def has(self, n):
        f = self.check()
        self.assertTrue(any(x.startswith(n) for x in f), f)

    def test_complete_cycle_passes(self):
        self.c.research("2026-12-13T06:20:00Z")
        self.c.loop("2026-12-13T06:25:00Z")
        self.assertEqual(self.check(), [])

    def test_scheduled_time_passed_but_loop_did_not_run(self):
        self.has("2 loop")

    def test_budget_guard_skipped_research(self):
        self.c.loop("2026-12-13T06:25:00Z")             # loop ran, research did not
        self.has("3 research")

    def test_failed_research_run_blocks(self):
        self.c.research("2026-12-13T06:20:00Z")
        self.c.loop("2026-12-13T06:25:00Z")
        self.c.research("2026-12-13T07:00:00Z", finish=False)   # later run crashed / still running
        self.has("5 trials")

    def test_report_replaced_after_loop(self):
        self.c.research("2026-12-13T06:20:00Z")
        self.c.loop("2026-12-13T06:25:00Z")
        (self.c.root / "reports" / "research.json").write_text(json.dumps(REPORT))
        self.has("4 report")

    def test_trial_count_from_registry(self):
        self.c.research("2026-12-13T06:20:00Z")
        self.c.loop("2026-12-13T06:25:00Z")
        f = self.check(grid_size=94)
        self.assertTrue(any(x.startswith("5 trials") for x in f), f)

    def test_stale_data(self):
        self.c.research("2026-12-13T06:20:00Z", report=dict(REPORT, latest_bar="2026-12-01"))
        self.c.loop("2026-12-13T06:25:00Z")
        self.has("6 data")

    def test_queue_not_from_loop(self):
        self.c.research("2026-12-13T06:20:00Z")
        self.c.loop("2026-12-13T06:25:00Z")
        (self.c.root / "reports" / "research_loop.json").write_text(json.dumps({"at": "other"}))
        self.has("6 queue")

    def test_open_research_pr_blocks(self):
        self.c.research("2026-12-13T06:20:00Z")
        self.c.loop("2026-12-13T06:25:00Z")
        self.assertTrue(self.check(open_prs=["https://x/pull/9"])[0].startswith("7 github"))
        self.assertTrue(self.check(open_prs=None)[0].startswith("7 github"))

    def test_broken_ledger(self):
        p = self.c.root / "ledger" / "research.jsonl"
        lines = p.read_text().splitlines()
        p.write_text("\n".join(lines[:1] + lines[2:]) + "\n")
        self.has("1 ledger")

    def test_never_ran(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ledger").mkdir()
            self.assertIn("never completed", pf.check(Path(d), NOW, grid_size=90, open_prs=[])[0])

    def test_registry_size_is_dynamic(self):
        from sharpstack.strategies import research_grid
        self.assertEqual(len(research_grid()), json.loads((ROOT / "reports" / "research.json").read_text())["trials"])


if __name__ == "__main__":
    unittest.main()

import datetime as dt
import json
import unittest
from pathlib import Path

from sharpstack.budget import job_minutes, plan

CONF = json.loads((Path(__file__).resolve().parent.parent / "config/budget.json").read_text())


class BudgetTest(unittest.TestCase):
    def test_job_minutes_round_up_per_job(self):
        jobs = [{"started_at": "2026-12-08T00:00:00Z", "completed_at": "2026-12-08T00:00:10Z"},
                {"started_at": "2026-12-08T00:00:00Z", "completed_at": "2026-12-08T00:02:01Z"},
                {"started_at": None, "completed_at": None}]
        self.assertEqual(job_minutes(jobs), 1 + 3)

    def test_modes(self):
        now = dt.datetime(2026, 12, 16, tzinfo=dt.timezone.utc)  # 15 of 31 days elapsed
        self.assertEqual(plan(600, now, CONF)["mode"], "full")        # ~1,240 projected
        p = plan(800, now, CONF)                                       # ~1,650 projected (83%)
        self.assertEqual(p["mode"], "essential")
        self.assertIn("jupiter_shadow", p["only"])
        self.assertEqual(plan(950, now, CONF)["mode"], "paused")       # ~1,960 projected (98%)

    def test_storage_forces_essential_and_paper_reserve_pauses(self):
        now = dt.datetime(2026, 12, 2, tzinfo=dt.timezone.utc)
        self.assertEqual(plan(10, now, CONF, storage_mb=900)["mode"], "essential")
        late = dt.datetime(2026, 12, 30, tzinfo=dt.timezone.utc)
        self.assertEqual(plan(1990, late, CONF)["mode"], "paused")


if __name__ == "__main__":
    unittest.main()

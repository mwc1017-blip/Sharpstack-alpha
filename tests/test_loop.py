import datetime as dt
import gzip
import tempfile
import unittest
from pathlib import Path

from sharpstack.collect.store import Store
from sharpstack.loop import E4_COST, run


class LoopTest(unittest.TestCase):
    def test_e4_first_look_and_queue(self):
        now = dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            st = Store(Path(d))
            st.add_first_seen([{"mint": f"m{i}", "reserve_usd_at_first_sight": 20_000} for i in range(40)])
            st.append_state("e4_entries.jsonl", [{"mint": f"m{i}", "ok": True, "at": "2026-08-01T00:00:00Z", "usd": 100}
                                                for i in range(40)])
            # half total losses, half +10%
            st.append_state("e4_exits.jsonl", [{"mint": f"m{i}", "horizon_h": h, "ok": i % 2 == 0,
                                                "usd_out_raw": "110000000"} for i in range(40) for h in (24, 168)])
            for k in range(95):
                day = dt.date(2026, 9, 1) + dt.timedelta(days=k)
                p = Path(d) / "jupiter_shadow" / f"{day:%Y/%m/%d}"
                p.mkdir(parents=True)
                with gzip.open(p / "r.jsonl.gz", "wt") as f:
                    f.write("{}\n")
            r = run(Path(d), now, write=False)
        e4 = r["analyses"]["E4"]
        self.assertEqual(e4["stage"], "first_look")
        h = e4["horizons"]["24"]
        self.assertEqual((h["exit_ok"], h["exit_no_route"]), (20, 20))
        self.assertAlmostEqual(h["mean_net"], (0.1 - 1.0) / 2 - E4_COST, places=9)
        self.assertIn("24", e4["unscreened_failure_horizons"])
        self.assertEqual(r["tasks"][0][0], "analysis_due")
        self.assertTrue(any("NEEDS_CLAUDE" in t[2] for t in r["tasks"]))

    def test_proposes_only_when_nothing_testable(self):
        r = run(Path("/nonexistent"), write=False)
        kinds = [t[0] for t in r["tasks"]]
        if "testable_now" in kinds:
            self.assertNotIn("propose", kinds)
            self.assertEqual(kinds[0], "testable_now")
        else:
            self.assertEqual(kinds[0], "propose")


if __name__ == "__main__":
    unittest.main()

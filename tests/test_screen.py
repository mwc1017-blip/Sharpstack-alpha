import gzip
import tempfile
import unittest
from pathlib import Path

from sharpstack.screen import screen, to_markdown

ROOT = Path(__file__).resolve().parent.parent


class ScreenTest(unittest.TestCase):
    def test_registry_maps_every_hypothesis(self):
        import json
        v = json.loads((ROOT / "config/venues.json").read_text())
        hyps = json.loads((ROOT / "research/hypotheses.json").read_text())["hypotheses"]
        for h in hyps:
            if h["status"] != "rejected":
                self.assertIn(h["id"], v["hypothesis_markets"], h["id"])
        for hid, m in v["hypothesis_markets"].items():
            for ven in m["signal_venues"] + m["exec_venues"]:
                self.assertIn(ven, v["venues"], (hid, ven))
            self.assertIn(m["market"], v["markets"])

    def test_all_venues_zero_cost(self):
        import json
        v = json.loads((ROOT / "config/venues.json").read_text())
        for name, ven in v["venues"].items():
            self.assertEqual(ven["cost_usd"], 0, name)

    def test_recorded_days_counted_and_ranked(self):
        with tempfile.TemporaryDirectory() as d:
            for day in ("01", "02", "03"):
                p = Path(d) / "jupiter_shadow/2026/12" / day
                p.mkdir(parents=True)
                for run in ("a", "b"):
                    with gzip.open(p / f"{run}.jsonl.gz", "wt") as f:
                        f.write("{}\n")
            s = screen(ROOT / "config/venues.json", ROOT / "research/hypotheses.json", Path(d))
        r = {x["id"]: x for x in s["rows"]}
        self.assertEqual(r["H6-solana-new-token-screen"]["days_recorded"], 3)
        self.assertEqual(r["H6-solana-new-token-screen"]["tier"], "recording")
        self.assertEqual(r["H1-funding-crowding"]["tier"], "rejected")  # E1 ran 2026-12-08
        self.assertEqual(s["rows"][-1]["tier"], "rejected")
        md = to_markdown(s)
        self.assertIn("3 of 90 days recorded", md)
        self.assertNotIn("Sharpe", md.split("## Rejected")[0])  # open hypotheses: readiness only, no performance


if __name__ == "__main__":
    unittest.main()

import math
import unittest

from sharpstack.altdata import TK_HIST, TK_MIN_HIST, oi_features, taker_z
from sharpstack.funding import zscores


def _naive_taker_z(dates, tk, L):
    share = []
    for i in range(len(dates)):
        rows = [tk.get(dates[j]) for j in range(i - L + 1, i + 1)] if i >= L - 1 else [None]
        share.append(sum(r[0] for r in rows) / sum(r[1] for r in rows) if all(rows) else None)
    out = []
    for i, x in enumerate(share):
        h = [v for v in share[max(0, i - TK_HIST):i] if v is not None]
        if x is None or len(h) < TK_MIN_HIST:
            out.append(None)
            continue
        mu = sum(h) / len(h)
        sd = math.sqrt(sum((v - mu) ** 2 for v in h) / (len(h) - 1))
        out.append((x - mu) / sd)
    return out


class AltDataTest(unittest.TestCase):
    def setUp(self):
        import random
        rng = random.Random(1)
        self.dates = [f"d{i:04d}" for i in range(400)]
        self.tk = {d: [rng.uniform(40, 60), 100.0] for d in self.dates if d != "d0200"}

    def test_rolling_taker_z_matches_naive(self):
        for L in (1, 3, 7):
            a, b = taker_z(self.dates, self.tk, L), _naive_taker_z(self.dates, self.tk, L)
            for x, y in zip(a, b):
                self.assertEqual(x is None, y is None)
                if x is not None:
                    self.assertAlmostEqual(x, y, places=6)

    def test_no_lookahead_taker(self):
        full = taker_z(self.dates, self.tk, 3)
        cut = taker_z(self.dates[:300], {d: v for d, v in self.tk.items() if d < "d0300"}, 3)
        self.assertEqual(full[:300], cut)

    def test_no_lookahead_funding_and_oi(self):
        f = {d: 0.0001 * (i % 13) for i, d in enumerate(self.dates)}
        self.assertEqual(zscores(self.dates, f)[:250], zscores(self.dates[:250], f))
        closes = [100 + (i % 17) for i in range(400)]
        oi = {d: 1e4 + 10 * (i % 29) for i, d in enumerate(self.dates)}
        self.assertEqual(oi_features(self.dates, closes, oi)[:250], oi_features(self.dates[:250], closes[:250], oi))


if __name__ == "__main__":
    unittest.main()


class FundingMeanTest(unittest.TestCase):
    def test_rolling_mean_no_lookahead_and_complete_windows(self):
        from sharpstack.funding import rolling_mean
        dates = [f"d{i:03d}" for i in range(60)]
        daily = {d: float(i) for i, d in enumerate(dates) if i != 20}
        m = rolling_mean(dates, daily, 7)
        self.assertIsNone(m[5])
        self.assertAlmostEqual(m[6], 3.0)
        self.assertTrue(all(m[i] is None for i in range(20, 27)))   # window containing the gap
        self.assertEqual(rolling_mean(dates[:40], daily, 7), m[:40])  # future data never changes past values

import tempfile
import unittest
from multiprocessing import Pool
from pathlib import Path

from sharpstack.ledger import Ledger, verify


def _writer(args):
    path, n, tag = args
    lg = Ledger(Path(path))  # opened before the other writer's appends: stale tail on purpose
    for i in range(n):
        lg.append("note", {"w": tag, "i": i})


class LedgerLockTest(unittest.TestCase):
    def test_concurrent_writers_keep_one_chain(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "l.jsonl")
            with Pool(4) as pool:
                pool.map(_writer, [(p, 50, t) for t in range(4)])
            r = verify(Path(p))
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["records"], 200)


if __name__ == "__main__":
    unittest.main()

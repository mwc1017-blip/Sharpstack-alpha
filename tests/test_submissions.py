"""Two-repository separation: research submissions are untrusted. Every bypass attempt here must fail."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sharpstack.submissions as sub
from sharpstack.ledger import Ledger
from sharpstack.sandbox import SubmissionRejected, isolation_prefix, run_signals, static_check, validate_signals

ROOT = Path(__file__).resolve().parents[1]
HAVE_DATA = (ROOT / "data" / "bars_1d").is_dir()
try:
    isolation_prefix()
    HAVE_SANDBOX = True
except SubmissionRejected:
    HAVE_SANDBOX = False

GOOD = '''
import math

def signal(v, state, params):
    """BTC, volatility-targeted: weight = min(cap, target / realised vol) when above its SMA."""
    c = v.closes("BTCUSDT", params["n"] + 1)
    if c is None:
        return None
    rets = [c[i] / c[i - 1] - 1 for i in range(1, len(c))]
    m = sum(rets) / len(rets)
    vol = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(365)
    if c[-1] <= sum(c) / len(c) or vol <= 0:
        return {}
    return {"BTCUSDT": min(params["cap"], params["target"] / vol)}
'''
META = {"family": "sub_btc_voltarget", "grid": [{"n": 30, "cap": 0.5, "target": 0.2}], "rebalance_every": 7,
        "benchmark": "bench_btc_hold", "hypothesis": "H-test", "rationale": "test", "data": ["spot klines"],
        "distinctness": {"nearest_rejected": ["tsmom_btc"], "justification": "x" * 160}}

ATTACKS = {
    "import os": "import os\ndef signal(v, s, p):\n    return {}",
    "from-import": "from os import system\ndef signal(v, s, p):\n    return {}",
    "statistics.sys": "import statistics\ndef signal(v, s, p):\n    return {}",
    "dunder attr": "def signal(v, s, p):\n    return ().__class__",
    "panel behind the view (look-ahead)": "def signal(v, s, p):\n    return v._p",
    "getattr": "def signal(v, s, p):\n    return getattr(v, 'x')",
    "dunder string": "def signal(v, s, p):\n    return {'a': '__class__'}",
    "eval": "def signal(v, s, p):\n    return eval('1')",
    "open file": "def signal(v, s, p):\n    open('gates.json', 'w')\n    return {}",
    "generator frame": "def signal(v, s, p):\n    g = (x for x in [1])\n    return g.gi_frame",
    "class": "class X:\n    pass\ndef signal(v, s, p):\n    return {}",
    "global": "def signal(v, s, p):\n    global q\n    return {}",
    "try/except": "def signal(v, s, p):\n    try:\n        return {}\n    except Exception:\n        return {}",
    "f-string": "def signal(v, s, p):\n    return {f'{v}': 1}",
    "top-level code": "x = print('hi')\ndef signal(v, s, p):\n    return {}",
    "decorator": "def d(f):\n    return f\n@d\ndef signal(v, s, p):\n    return {}",
    "no signal()": "def other(v, s, p):\n    return {}",
}


class StaticRules(unittest.TestCase):
    def test_good_passes(self):
        self.assertEqual(static_check(GOOD), [])

    def test_every_attack_is_refused(self):
        for name, src in ATTACKS.items():
            with self.subTest(name):
                self.assertNotEqual(static_check(src), [], name)


class OutputValidation(unittest.TestCase):
    G = [{"n": 1}]
    K = '{"n": 1}'

    def check(self, w):
        with mock.patch("sharpstack.sandbox.ROOT", Path("/nonexistent")):
            return validate_signals({self.K: {"2024-01-01": w}}, self.G)

    def test_leverage_refused(self):
        with self.assertRaises(SubmissionRejected):
            self.check({"BTCUSDT": 1.5})

    def test_short_refused(self):
        with self.assertRaises(SubmissionRejected):
            self.check({"BTCUSDT": -0.5})

    def test_nan_refused(self):
        with self.assertRaises(SubmissionRejected):
            self.check({"BTCUSDT": float("nan")})

    def test_grid_mismatch_refused(self):
        with self.assertRaises(SubmissionRejected):
            validate_signals({'{"n": 2}': {}}, self.G)


class Isolation(unittest.TestCase):
    @unittest.skipUnless(HAVE_SANDBOX, "no isolation available here")
    def test_child_has_no_network_and_is_not_our_uid(self):
        import subprocess
        import sys
        pre, kind = isolation_prefix()
        code = ("import os,socket;s=socket.socket();s.settimeout(2);n=s.connect_ex(('1.1.1.1',443));"
                "print(n, os.getuid())")
        out = subprocess.run(pre + [sys.executable, "-c", code], capture_output=True, text=True).stdout.split()
        self.assertNotEqual(out[0], "0")                 # connection refused/unreachable
        if kind == "net+uid":
            self.assertEqual(out[1], "65534")
            r = subprocess.run(pre + [sys.executable, "-c", f"open({str(ROOT / 'config' / 'gates.json')!r}, 'a')"],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)          # cannot write the core checkout


@unittest.skipUnless(HAVE_DATA and HAVE_SANDBOX and __import__("os").environ.get("SHARPSTACK_SLOW_TESTS") == "1",
                     "slow (about 3 min): set SHARPSTACK_SLOW_TESTS=1; needs market data and the sandbox")
class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.core = self.tmp / "core"
        (self.core / "ledger").mkdir(parents=True)
        self.patches = [mock.patch.object(sub, k, self.core / v) for k, v in {
            "REGISTRY": "registry.json", "STORE": "store", "MIRROR": "mirror.json", "LEDGER": "ledger/research.jsonl",
            "SIGNALS": "signals"}.items()]
        for p in self.patches:
            p.start()
        self.res = self.tmp / "research"
        Ledger(self.res / "ledger" / "trials.jsonl").append("trial", {"n": 1})

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def submit(self, name, src, meta):
        d = self.res / "submissions" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "signal.py").write_text(src)
        (d / "submission.json").write_text(json.dumps(meta))

    def test_good_registers_and_bad_ones_are_refused(self):
        self.submit("a_good", GOOD, META)
        self.submit("b_rename", GOOD.replace("vol", "sigma"), dict(META, family="sub_btc_renamed"))
        self.submit("c_lookahead", "def signal(v, s, p):\n    return {'BTCUSDT': 0.5} if v.close('BTCUSDT', -3) else {}",
                    dict(META, family="sub_peek", distinctness={"nearest_rejected": ["tsmom_btc", "breakout"], "justification": "x" * 160}))
        self.submit("d_rejected_name", GOOD, dict(META, family="funding_xs"))
        self.submit("e_same_data_unnamed", GOOD.replace("0.2", "0.3"), dict(META, family="sub_btc_vt2",
                    distinctness={"nearest_rejected": [], "justification": "x" * 160}))
        self.submit("f_big_grid", GOOD, dict(META, family="sub_big", grid=[{"n": i, "cap": .5, "target": .2} for i in range(9)]))
        out = sub.import_submissions(self.res, now=dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc))
        self.assertEqual(out["registered"], ["sub_btc_voltarget"])
        why = {r["dir"]: " ".join(r["reasons"]) for r in out["refused"]}
        self.assertIn("rename", why["b_rename"])
        self.assertIn("LookAheadError", why["c_lookahead"])
        self.assertIn("already exists", why["d_rejected_name"])
        self.assertIn("already used", why["e_same_data_unnamed"])
        self.assertIn("grid", why["f_big_grid"])
        # registered copy is what the core uses; the research repo can change afterwards without effect
        (self.res / "submissions" / "a_good" / "signal.py").write_text("def signal(v, s, p):\n    return {}")
        self.assertEqual((self.core / "store" / "sub_btc_voltarget" / "signal.py").read_text(), GOOD)
        self.assertEqual(sub.prospective_reason("sub_btc_voltarget", "2026-12-31"),
                         "SUBMISSION_PROSPECTIVE_DAYS_21_BELOW_90")
        self.assertIsNone(sub.prospective_reason("sub_btc_voltarget", "2027-03-10"))

    def test_rewritten_research_ledger_blocks_import(self):
        self.submit("a_good", GOOD, META)
        sub.import_submissions(self.res)
        p = self.res / "ledger" / "trials.jsonl"
        p.unlink()
        Ledger(p).append("trial", {"n": 999})            # history replaced
        self.submit("z", GOOD, dict(META, family="sub_other"))
        out = sub.import_submissions(self.res)
        self.assertIn("rewritten", out["ledger"])
        self.assertEqual(out["registered"], [])


if __name__ == "__main__":
    unittest.main()

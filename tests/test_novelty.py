import copy
import importlib.util
import json
import unittest
from dataclasses import dataclass
from pathlib import Path

from sharpstack.strategies import Strategy, FundingXS

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("novelty", ROOT / "scripts" / "check_novelty.py")
nv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nv)


@dataclass(kw_only=True)
class RenamedFundingXS(Strategy):
    """Same code as FundingXS, renamed variables, params and class: a superficial rename."""
    family: str = "crowd_unwind"
    rebalance_every: int = 7

    def targets(self, view, held, st):
        n, top = self.params["window"], self.params["count"]
        ranked = sorted((x, sym) for sym in view.universe() if (x := view.funding_mean(sym, n)) is not None)
        return {sym: 1.0 / top for _, sym in ranked[:top]}


@dataclass(kw_only=True)
class FundingTrendNew(Strategy):
    """Different code, but it reads only funding (already used by rejected families)."""
    family: str = "funding_trend"

    def targets(self, v, holdings, state):
        m = v.funding_mean("BTCUSDT", 30)
        return {"BTCUSDT": 1.0} if m is not None and m > 0 else {}


@dataclass(kw_only=True)
class SolanaThing(Strategy):
    family: str = "sol_new"

    def targets(self, v, holdings, state):
        return {}


HYP = json.loads((ROOT / "research" / "hypotheses.json").read_text())
REG = json.loads((ROOT / "research" / "rejected_registry.json").read_text())
JUST = "x" * 160


def grid(extra=None, mutate=None):
    g = copy.deepcopy({k: {"cls": v["cls"], "params": list(v["params"])} for k, v in nv.grid_by_family().items()})
    for fam, cls, params in (extra or []):
        g[fam] = {"cls": cls, "params": sorted(json.dumps(p, sort_keys=True) for p in params)}
    if mutate:
        mutate(g)
    return g


def hyp_with(new):
    h = copy.deepcopy(HYP)
    h["hypotheses"].append(new)
    return h


class Novelty(unittest.TestCase):
    def run_check(self, head_hyp=None, head_reg=None, g=None):
        return nv.check(HYP, head_hyp or HYP, REG, head_reg or REG, g or grid())

    def test_current_registry_passes(self):
        self.assertEqual(self.run_check()[0], [])

    def test_every_rejected_family_fingerprinted(self):
        for h in HYP["hypotheses"]:
            if h["status"] == "rejected":
                for f in h["families"]:
                    self.assertIn(f, REG["families"])

    def test_rename_is_refused(self):
        h = hyp_with({"id": "H99", "status": "registered", "families": ["crowd_unwind"],
                      "distinctness": {"nearest_rejected": ["funding_xs"], "justification": JUST}})
        fails, _ = self.run_check(h, g=grid([("crowd_unwind", RenamedFundingXS, [{"window": 14, "count": 7}])]))
        self.assertTrue(any(f.startswith("R5") for f in fails), fails)

    def test_new_params_on_rejected_family_refused(self):
        def add(g):
            g["funding_xs"]["params"] = sorted(g["funding_xs"]["params"] + ['{"k": 3, "lookback_d": 14}'])
        fails, _ = self.run_check(g=grid(mutate=add))
        self.assertTrue(any(f.startswith("R4") for f in fails), fails)

    def test_unrejecting_refused(self):
        h = copy.deepcopy(HYP)
        next(x for x in h["hypotheses"] if x["id"].startswith("H12"))["status"] = "registered"
        self.assertTrue(any(f.startswith("R1") for f in self.run_check(h)[0]))

    def test_registry_append_only(self):
        r = copy.deepcopy(REG)
        del r["families"]["funding_xs"]
        fails = self.run_check(head_reg=r)[0]
        self.assertTrue(any(f.startswith("R2") for f in fails))

    def test_same_data_needs_justification(self):
        new = {"id": "H98", "status": "registered", "families": ["funding_trend"]}
        g = grid([("funding_trend", FundingTrendNew, [{}])])
        fails, _ = self.run_check(hyp_with(new), g=g)
        self.assertTrue(any(f.startswith("R7") for f in fails) and any(f.startswith("R6") for f in fails), fails)
        new["distinctness"] = {"nearest_rejected": ["funding_xs"], "justification": JUST}
        fails, review = self.run_check(hyp_with(new), g=g)
        self.assertEqual(fails, [])
        self.assertTrue(review and review[0].startswith("REVIEW funding_trend"))

    def test_new_data_passes_with_justification(self):
        new = {"id": "H97", "status": "registered", "families": ["sol_new"],
               "distinctness": {"nearest_rejected": [], "justification": JUST}}
        self.assertEqual(self.run_check(hyp_with(new), g=grid([("sol_new", SolanaThing, [{}])])), ([], []))


if __name__ == "__main__":
    unittest.main()

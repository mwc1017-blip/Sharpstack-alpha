"""Novelty guard (Matt, 2026-12-09): a rejected hypothesis cannot come back renamed or re-parameterised.

usage:
  python3 scripts/check_novelty.py <base-ref>      # check HEAD against base (research-task PRs)
  python3 scripts/check_novelty.py --record        # append fingerprints for newly rejected families

What it enforces (FAIL = exit 1; the research task must not open a PR):
  R1 A hypothesis rejected at base stays rejected at HEAD, with the same families (once listed).
  R2 research/rejected_registry.json is append-only: entries present at base are unchanged.
  R3 Every family of a rejected hypothesis has a fingerprint in the registry.
  R4 A rejected family's grid is frozen: no added, removed or changed parameter sets.
  R5 A new family whose signal code is the same as a rejected family's after renaming every
     variable, string and class name ("mechanism fingerprint") is refused as a rename.
  R6 Every hypothesis added after base carries `distinctness`: `nearest_rejected` (list) and a
     `justification` of at least 150 characters saying what new information or mechanism it uses.
  R7 A new family that reads only data a rejected family already read (e.g. only funding) must name
     that family in its hypothesis's distinctness.nearest_rejected; it is printed as REVIEW so the
     PR body shows it to Matt.
Limits, stated plainly: the fingerprint catches renames and parameter-only changes of the same code.
A genuinely rewritten signal on the same data is not provably different; R7 makes it visible and
documented instead, and Matt reviews every research PR before merge.
"""
from __future__ import annotations

import ast
import hashlib
import inspect
import json
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HYP = "research/hypotheses.json"
REG = "research/rejected_registry.json"
# View methods that read market information (universe() is shared plumbing, not a signal input).
DATA_METHODS = {"close", "closes", "ret", "adv", "funding_z", "funding_mean", "oi", "taker_z",
                "listed_days", "open_at"}
MIN_JUSTIFICATION = 150


class _Norm(ast.NodeTransformer):
    def __init__(self):
        self.names: dict[str, str] = {}
        self.strs: dict[str, str] = {}

    def _n(self, x: str) -> str:
        return self.names.setdefault(x, f"v{len(self.names)}")

    def visit_Name(self, node):
        node.id = self._n(node.id)
        return node

    def visit_arg(self, node):
        node.arg = self._n(node.arg)
        node.annotation = None
        return node

    def visit_FunctionDef(self, node):
        node.name = "f"
        if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            node.body = node.body[1:] or [ast.Pass()]
        node.returns = None
        node.decorator_list = []
        self.generic_visit(node)
        return node

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            node.value = self.strs.setdefault(node.value, f"s{len(self.strs)}")
        return node


def fingerprint(cls) -> dict:
    """Mechanism fingerprint of a Strategy class: its resolved targets() with names, strings and
    docstrings normalised, plus non-parameter class attributes (rebalance_every, fill_hour)."""
    src = textwrap.dedent(inspect.getsource(cls.targets))
    tree = ast.parse(src)
    data = sorted({n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in DATA_METHODS})
    norm = ast.dump(_Norm().visit(tree), annotate_fields=False)
    inst = cls(params={})
    attrs = {k: getattr(inst, k) for k in ("rebalance_every", "fill_hour", "kind") if hasattr(inst, k)}
    mech = hashlib.sha256((norm + json.dumps(attrs, sort_keys=True)).encode()).hexdigest()
    return {"mechanism_sha256": mech, "data_methods": data, "attrs": attrs}


def grid_by_family() -> dict[str, dict]:
    from sharpstack.strategies import research_grid
    out: dict[str, dict] = {}
    for s in research_grid(include_submissions=False):   # submissions: sharpstack/submissions.py
        e = out.setdefault(s.family, {"cls": type(s), "params": []})
        e["params"].append(s.params)
    for e in out.values():
        e["params"] = sorted(json.dumps(p, sort_keys=True) for p in e["params"])
    return out


def _load(text: str | None, default):
    return json.loads(text) if text else default


def _git_show(base: str, path: str) -> str | None:
    r = subprocess.run(["git", "show", f"{base}:{path}"], cwd=ROOT, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _rejected(hyp: dict) -> dict[str, dict]:
    return {h["id"]: h for h in hyp.get("hypotheses", []) if h.get("status") == "rejected"}


def _families(h: dict) -> list[str]:
    f = h.get("families", [])
    return list(f) if isinstance(f, list) else []


def check(base_hyp: dict, head_hyp: dict, base_reg: dict, head_reg: dict, grid: dict) -> tuple[list, list]:
    fails, review = [], []
    head_by_id = {h["id"]: h for h in head_hyp.get("hypotheses", [])}
    for hid, h in _rejected(base_hyp).items():                                        # R1
        now = head_by_id.get(hid)
        if now is None or now.get("status") != "rejected":
            fails.append(f"R1 {hid} was rejected and is now {None if now is None else now.get('status')}")
        elif _families(h) and _families(now) != _families(h):
            fails.append(f"R1 {hid} families changed {_families(h)} -> {_families(now)}")
    for fam, e in base_reg.get("families", {}).items():                               # R2
        if head_reg.get("families", {}).get(fam) != e:
            fails.append(f"R2 registry entry {fam} changed or removed (append-only)")
    reg = head_reg.get("families", {})
    for hid, h in _rejected(head_hyp).items():                                        # R3
        for fam in _families(h):
            if fam not in reg:
                fails.append(f"R3 rejected family {fam} ({hid}) has no fingerprint; run --record")
    for fam, g in grid.items():
        if fam in reg:                                                                 # R4
            if g["params"] != reg[fam]["params"]:
                fails.append(f"R4 grid of rejected family {fam} changed")
            continue
        fp = fingerprint(g["cls"])
        same = [f for f, e in reg.items() if e["mechanism_sha256"] == fp["mechanism_sha256"]]
        if same:                                                                       # R5
            fails.append(f"R5 {fam} has the same mechanism as rejected {same} (rename/parameter change)")
            continue
        owner = next((h for h in head_hyp.get("hypotheses", []) if fam in _families(h)), None)
        overlap = [f for f, e in reg.items() if fp["data_methods"] and set(fp["data_methods"]) <= set(e["data_methods"])]
        if overlap:                                                                    # R7
            named = set((owner or {}).get("distinctness", {}).get("nearest_rejected", []))
            if owner is None or not set(overlap) & named:
                fails.append(f"R7 {fam} reads only data already used by rejected {overlap}; its hypothesis "
                             "must list one of them in distinctness.nearest_rejected with a justification")
            else:
                review.append(f"REVIEW {fam}: same data as rejected {overlap}; justification: "
                              f"{owner['distinctness'].get('justification', '')[:200]}")
    base_ids = {h["id"] for h in base_hyp.get("hypotheses", [])}
    for h in head_hyp.get("hypotheses", []):                                           # R6
        if h["id"] in base_ids:
            continue
        d = h.get("distinctness") or {}
        if not isinstance(d.get("nearest_rejected"), list) or len(d.get("justification", "")) < MIN_JUSTIFICATION:
            fails.append(f"R6 new hypothesis {h['id']} lacks distinctness.nearest_rejected and a "
                         f">= {MIN_JUSTIFICATION}-char justification")
    return fails, review


def record() -> int:
    hyp = json.loads((ROOT / HYP).read_text())
    p = ROOT / REG
    reg = _load(p.read_text() if p.exists() else None, {"_note": "append-only; see scripts/check_novelty.py", "families": {}})
    grid = grid_by_family()
    added = []
    for hid, h in _rejected(hyp).items():
        for fam in _families(h):
            if fam in reg["families"] or fam not in grid:
                continue
            reg["families"][fam] = {"hypothesis": hid, "params": grid[fam]["params"], **fingerprint(grid[fam]["cls"])}
            added.append(fam)
    p.write_text(json.dumps(reg, indent=1, sort_keys=True) + "\n")
    print("recorded:", ", ".join(added) or "nothing new")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--record"]:
        return record()
    base = argv[0] if argv else "origin/main"
    head_hyp = json.loads((ROOT / HYP).read_text())
    head_reg = _load((ROOT / REG).read_text() if (ROOT / REG).exists() else None, {})
    fails, review = check(_load(_git_show(base, HYP), {}), head_hyp, _load(_git_show(base, REG), {}),
                          head_reg, grid_by_family())
    for r in review:
        print(r)
    if fails:
        print("NOVELTY CHECK FAILED:\n  " + "\n  ".join(fails))
        return 1
    print("novelty check ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

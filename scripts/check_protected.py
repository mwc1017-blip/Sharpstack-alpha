"""Fail if a branch changes anything an automated research run may not touch.
usage: python3 scripts/check_protected.py <base-ref>"""

import json
import subprocess
import sys

PROTECTED_PREFIXES = (
    "config/capital/", "sharpstack/capital/", "approvals/", ".github/", "ledger/paper",
    "ledger/audit/", "paper/",
)
PROTECTED_FILES = {
    "docs/PROMOTION_CRITERIA.md", "docs/CAPITAL_POLICY.md", "docs/CAPITAL_MANAGEMENT.md",
    "config/budget.json", "config/broker_paper.json", "sharpstack/paper.py", "sharpstack/operate.py",
    "sharpstack/stats.py", "sharpstack/costs.py", "CLAUDE.md", "scripts/check_protected.py",
    "scripts/research_task_preflight.py", "prompts/research-task.md", "tests/test_preflight.py",
    "scripts/check_novelty.py", "tests/test_novelty.py",
}


def changed(base):
    out = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True, check=True)
    return [x for x in out.stdout.split() if x]


def gates_ok(base):
    old = json.loads(subprocess.run(["git", "show", f"{base}:config/gates.json"], capture_output=True, text=True, check=True).stdout)
    new = json.load(open("config/gates.json"))
    o, n = dict(old), dict(new)
    ob, nb = o.pop("gates"), n.pop("gates")
    oc, nc = o.pop("changes", []), n.pop("changes", [])
    if o != n or nc[:len(oc)] != oc:
        return False
    obf, nbf = ob.pop("benchmark_by_family", {}), nb.pop("benchmark_by_family", {})
    return ob == nb and all(nbf.get(k) == v for k, v in obf.items())  # only additions allowed


def main():
    base = sys.argv[1]
    bad = [f for f in changed(base) if f in PROTECTED_FILES or f.startswith(PROTECTED_PREFIXES)]
    if "config/gates.json" in changed(base) and not gates_ok(base):
        bad.append("config/gates.json (thresholds, methods or existing mappings changed)")
    if bad:
        print("PROTECTED PATHS CHANGED:\n  " + "\n  ".join(bad))
        return 1
    print("protected paths unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())

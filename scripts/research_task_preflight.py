"""Preflight for the weekly Claude research task (Matt, 2026-12-08).

The task must not assume the deterministic research loop finished just because its scheduled
time has passed. It starts only if ALL of these hold on the checked-out commit (origin/main):

  1. `ledger/research.jsonl` verifies (hash chain intact).
  2. The newest `loop_run` record is at most --max-age-hours old.
  3. A `run_finished` record precedes that loop_run, is at most --max-age-hours old, and its
     report_sha256 equals the sha256 of `reports/research.json` as committed.
  4. `reports/research.json` covers every registered trial (trials == len(research_grid())).
  5. `reports/research_loop.json` "at" equals the loop_run record's "at" (report is current).

Exit 0 and print PREFLIGHT OK, or exit 1 and print each failed check. On exit 1 the task stops,
does no research, and reports the failures in the conversation.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _ts(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def check(root: Path, now: dt.datetime, max_age_h: float, grid_size: int | None = None) -> list[str]:
    from sharpstack.ledger import Ledger, verify
    fails = []
    led = root / "ledger" / "research.jsonl"
    v = verify(led)
    if not v.get("ok"):
        fails.append(f"ledger verify failed: {v}")
    recs = Ledger(led).records()
    age = dt.timedelta(hours=max_age_h)
    loops = [i for i, r in enumerate(recs) if r["kind"] == "loop_run"]
    if not loops:
        return fails + ["no loop_run record: the deterministic loop has never completed"]
    li = loops[-1]
    loop = recs[li]
    if now - _ts(loop["ts_utc"]) > age:
        fails.append(f"last loop_run {loop['ts_utc']} is older than {max_age_h} h")
    runs = [r for r in recs[:li] if r["kind"] == "run_finished"]
    if not runs:
        fails.append("no run_finished record before the last loop_run")
    else:
        run = runs[-1]
        if now - _ts(run["ts_utc"]) > age:
            fails.append(f"last research run {run['ts_utc']} is older than {max_age_h} h "
                         "(loop ran without research, e.g. budget guard not 'full')")
        rep = root / "reports" / "research.json"
        sha = hashlib.sha256(rep.read_bytes()).hexdigest() if rep.exists() else None
        if sha != run["payload"].get("report_sha256"):
            fails.append("reports/research.json does not match the last run_finished report_sha256")
    rep = root / "reports" / "research.json"
    if rep.exists():
        if grid_size is None:
            from sharpstack.strategies import research_grid
            grid_size = len(research_grid())
        trials = json.loads(rep.read_text()).get("trials")
        if trials != grid_size:
            fails.append(f"report covers {trials} trials, registry has {grid_size}")
    lj = root / "reports" / "research_loop.json"
    if not lj.exists() or json.loads(lj.read_text()).get("at") != loop["payload"].get("at"):
        fails.append("reports/research_loop.json is not the output of the last loop_run")
    return fails


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-age-hours", type=float, default=30.0)
    a = ap.parse_args()
    fails = check(ROOT, dt.datetime.now(dt.timezone.utc), a.max_age_hours)
    if fails:
        print("PREFLIGHT FAILED")
        for f in fails:
            print(" -", f)
        return 1
    print("PREFLIGHT OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())

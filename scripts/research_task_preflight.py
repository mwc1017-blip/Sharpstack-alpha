"""Preflight for the weekly Claude research task (Matt, 2026-12-08 and 2026-12-09).

The task must not assume the deterministic research loop finished just because its scheduled time
has passed. Every check reads committed artefacts of ONE cycle and ties them together by run id,
ledger sequence number and sha256; no check accepts a timestamp in place of a completed step.

  1. ledger    `ledger/research.jsonl` verifies (hash chain intact).
  2. loop      the newest `loop_run` record exists and is at most --max-age-hours old.
  3. research  that loop_run names a research run (research_run_id, research_finished_seq) and that
               run_finished record exists, has the same run id, and comes AFTER the previous loop_run:
               research actually ran in this cycle (a loop whose research step was skipped by the
               budget guard, or failed, names an older run and fails here).
  4. report    sha256(reports/research.json) == the run_finished report_sha256 == the loop_run's
               report_sha256: ledger, report and loop are one cycle.
  5. trials    reports/research.json covers len(research_grid()) trials, computed from the registry
               at run time (never a constant), and no research run was started after the bound run
               without finishing (a failed or still-running run blocks the cycle).
  6. queue     reports/research_loop.json "at" equals the loop_run's "at" (the queue is its output),
               and the report's latest_bar is at most --max-data-lag-days before today (stale data fails).
  7. github    no open pull request from a claude/research-task-* branch: an unmerged cycle's trials
               are not on main yet, so the next cycle would undercount them. (--skip-github for tests.)

Exit 0 and print PREFLIGHT OK, or exit 1 and print each failed check. On exit 1 the task stops,
does no research, and reports the failures in the conversation.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
REPO = "mwc1017-blip/sharpstack-alpha"


def _ts(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def open_research_prs() -> list[str] | None:
    r = subprocess.run(["gh", "api", f"repos/{REPO}/pulls?state=open&per_page=100",
                        "--jq", '.[] | select(.head.ref | startswith("claude/research-task-")) | .html_url'],
                       capture_output=True, text=True)
    return r.stdout.split() if r.returncode == 0 else None


def check(root: Path, now: dt.datetime, max_age_h: float = 30.0, max_lag_days: int = 3,
          grid_size: int | None = None, open_prs: list[str] | None = ()) -> list[str]:
    from sharpstack.ledger import Ledger, verify
    fails = []
    led = root / "ledger" / "research.jsonl"
    v = verify(led)
    if not v.get("ok"):
        return [f"1 ledger: hash chain broken {v}"]
    recs = Ledger(led).records()
    loops = [r for r in recs if r["kind"] == "loop_run"]
    if not loops:
        return ["2 loop: no loop_run record; the deterministic loop has never completed"]
    loop = loops[-1]
    prev_loop_seq = loops[-2]["seq"] if len(loops) > 1 else 0
    if now - _ts(loop["ts_utc"]) > dt.timedelta(hours=max_age_h):
        fails.append(f"2 loop: last loop_run {loop['ts_utc']} is older than {max_age_h} h")
    lp = loop["payload"]
    fin = next((r for r in recs if r["seq"] == lp.get("research_finished_seq")), None)
    if fin is None or fin["kind"] != "run_finished" or fin["payload"].get("run_id") != lp.get("research_run_id"):
        fails.append("3 research: loop_run does not name a finished research run")
    elif fin["seq"] < prev_loop_seq:
        fails.append(f"3 research: no research run finished in this cycle (bound run {lp.get('research_run_id')} "
                     "predates the previous loop; research step skipped or failed)")
    rep = root / "reports" / "research.json"
    rsha = _sha(rep)
    if fin is None or rsha is None or rsha != fin["payload"].get("report_sha256") or rsha != lp.get("report_sha256"):
        fails.append("4 report: reports/research.json, the run_finished hash and the loop_run hash disagree")
    if rep.exists():
        if grid_size is None:
            from sharpstack.strategies import research_grid
            grid_size = len(research_grid())
        r = json.loads(rep.read_text())
        if r.get("trials") != grid_size:
            fails.append(f"5 trials: report covers {r.get('trials')} trials, registry has {grid_size}")
        lb = r.get("latest_bar")
        if not lb or (now.date() - dt.date.fromisoformat(lb)).days > max_lag_days:
            fails.append(f"6 data: latest bar {lb} is more than {max_lag_days} days old")
    if fin is not None:
        started = [x for x in recs if x["kind"] == "run_started" and x["seq"] > fin["seq"]]
        if started:
            fails.append(f"5 trials: research run started at seq {started[-1]['seq']} never finished "
                         "(failed or running concurrently)")
    lj = root / "reports" / "research_loop.json"
    if not lj.exists() or json.loads(lj.read_text()).get("at") != lp.get("at"):
        fails.append("6 queue: reports/research_loop.json is not the output of the last loop_run")
    if open_prs is None:
        fails.append("7 github: could not list open pull requests")
    elif open_prs:
        fails.append("7 github: previous research-task PR still open (merge or close it first): " + " ".join(open_prs))
    return fails


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-age-hours", type=float, default=30.0)
    ap.add_argument("--max-data-lag-days", type=int, default=3)
    ap.add_argument("--skip-github", action="store_true")
    a = ap.parse_args()
    fails = check(ROOT, dt.datetime.now(dt.timezone.utc), a.max_age_hours, a.max_data_lag_days,
                  open_prs=() if a.skip_github else open_research_prs())
    if fails:
        print("PREFLIGHT FAILED")
        for f in fails:
            print(" -", f)
        return 1
    print("PREFLIGHT OK (7 checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

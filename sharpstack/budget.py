"""GitHub Actions minutes and storage guard. Read-only GitHub API (repo-scoped GITHUB_TOKEN inside
a workflow). Billing rounds each job up to a whole minute, so minutes are counted per job.

Priority when short: 1. paper step (never skipped by this guard), 2. essential Solana collectors
(data lost forever if not recorded), 3. everything else (books, coverage, sentiment)."""

from __future__ import annotations

import calendar
import datetime as dt
import json
import math
import os
import urllib.request
from pathlib import Path

API = "https://api.github.com"
ROOT = Path(__file__).resolve().parent.parent


def job_minutes(jobs: list[dict]) -> int:
    total = 0
    for j in jobs:
        a, b = j.get("started_at"), j.get("completed_at")
        if a and b:
            secs = (dt.datetime.fromisoformat(b.replace("Z", "+00:00")) -
                    dt.datetime.fromisoformat(a.replace("Z", "+00:00"))).total_seconds()
            total += max(1, math.ceil(secs / 60))
    return total


def _get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def month_usage(repo: str, token: str, now: dt.datetime) -> dict:
    """Billable minutes and failures this calendar month, per workflow, from the runs API."""
    start = now.strftime("%Y-%m-01")
    per, failed, runs, page = {}, 0, 0, 1
    while True:
        body = _get(f"{API}/repos/{repo}/actions/runs?created=%3E%3D{start}&per_page=100&page={page}", token)
        items = body.get("workflow_runs", [])
        for run in items:
            runs += 1
            failed += run.get("conclusion") == "failure"
            jobs = _get(f"{API}/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100", token).get("jobs", [])
            per[run["name"]] = per.get(run["name"], 0) + job_minutes(jobs)
        if len(items) < 100:
            break
        page += 1
    return {"month": start[:7], "runs": runs, "failed_runs": failed, "minutes_by_workflow": per,
            "minutes": sum(per.values())}


def plan(minutes_mtd: int, now: dt.datetime, conf: dict, storage_mb: float | None = None) -> dict:
    if "allowance_minutes" not in conf:  # dollar allowance -> Linux 2-core minutes
        conf = dict(conf, allowance_minutes=conf["allowance_usd"] / conf["rate_usd_per_minute"],
                    paper_reserve_minutes_per_day=conf["paper_reserve_usd_per_day"] / conf["rate_usd_per_minute"])
    days = calendar.monthrange(now.year, now.month)[1]
    elapsed = max(now.day - 1 + now.hour / 24, 0.5)
    projected = minutes_mtd / elapsed * days
    share = projected / conf["allowance_minutes"]
    remaining_days = days - elapsed
    paper_need = conf["paper_reserve_minutes_per_day"] * remaining_days
    headroom = conf["allowance_minutes"] - minutes_mtd - paper_need
    mode = "full"
    reasons = []
    if share > conf["essential_above_projected_share"]:
        mode, _ = "essential", reasons.append(f"projected {projected:.0f} min > {conf['essential_above_projected_share']:.0%} of allowance")
    if storage_mb is not None and storage_mb > conf["storage_limit_mb"]:
        mode, _ = "essential", reasons.append(f"datasets {storage_mb:.0f} MB > {conf['storage_limit_mb']} MB")
    if share > conf["pause_above_projected_share"] or headroom <= 0:
        mode, _ = "paused", reasons.append("allowance reserved for the paper step")
    return {"mode": mode, "minutes_mtd": minutes_mtd,
            "usd_mtd": round(minutes_mtd * conf.get("rate_usd_per_minute", 0.006), 3), "projected_month": round(projected),
            "allowance": conf["allowance_minutes"], "projected_share": round(share, 3),
            "paper_reserve_remaining": round(paper_need), "headroom": round(headroom),
            "storage_mb": storage_mb, "reasons": reasons,
            "only": conf["essential_collectors"] if mode == "essential" else None}


def run(out: Path | None = None, storage_dir: str | None = None) -> dict:
    conf = json.loads((ROOT / "config" / "budget.json").read_text())
    now = dt.datetime.now(dt.timezone.utc)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    usage = month_usage(repo, token, now) if repo and token else {"minutes": 0, "note": "no GITHUB_TOKEN: usage unknown"}
    mb = None
    if storage_dir and Path(storage_dir).is_dir():
        mb = sum(p.stat().st_size for p in Path(storage_dir).rglob("*") if p.is_file()) / 1e6
    res = {"usage": usage, "plan": plan(usage["minutes"], now, conf, mb), "at": now.isoformat(timespec="seconds")}
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, indent=1))
    return res

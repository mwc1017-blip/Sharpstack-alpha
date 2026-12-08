# Weekly research task (Claude Code cloud scheduled task) — DRAFT, not yet scheduled

Runs on Matt's subscription with usage credits OFF (runs past the limit are rejected, never billed).
Separate from the deterministic paper book and capital management: it never touches them.

## Hard rules (a run that breaks one stops and reports instead)
1. Never merge, approve, close or force-push anything. Output is one branch + one pull request.
2. Never modify protected paths: risk and qualification criteria, capital, paper trading,
   workflows, budget, approvals. `python3 scripts/check_protected.py origin/main` must pass
   before the PR is opened. Gates may only gain a benchmark mapping for a new family.
3. No spend, no keys, no accounts, no live orders, no paid data, no new dependencies.
4. Pre-register before testing: hypothesis, data, signal, fill timing, grid, benchmark and
   rejection criteria are committed (docs/PHASE2.md + research/hypotheses.json) in a commit that
   precedes the first run. The grid is final; every point is a counted trial.
5. One research process at a time (`python3 -m sharpstack research`, foreground).
6. Report every result, including failures; never reinterpret a failure as evidence for
   another market; never loosen a criterion.

## Steps
1. Read `research/hypotheses.json`, `reports/research.json`, `reports/research_queue.md` and the
   last review in `reports/research_task/`. Write a short review of what failed and why.
2. Choose ONE hypothesis that is genuinely distinct from everything registered (priority:
   alternative market intelligence, Solana, on-chain), whose data is free and reachable now.
   If none is testable, say so and stop after the review.
3. Pre-register it (commit 1).
4. Implement the signal with look-ahead tests; `python3 -m unittest discover -s tests` passes.
5. Fetch data (checksummed), run `python3 -m sharpstack research`, then `python3 -m sharpstack
   verify`, plus the pre-registered secondary checks.
6. Record the verdict in `research/hypotheses.json` (rejected stays rejected), commit (commit 2).
7. Run `scripts/check_protected.py`, push the branch, open a PR, post the 8-section report.

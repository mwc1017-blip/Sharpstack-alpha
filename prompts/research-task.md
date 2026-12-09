# Weekly research task (Claude Code cloud scheduled task). Approved in principle 2026-12-08; created only after merges + manual tests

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

## Preflight (before anything else)
0. `python3 scripts/research_task_preflight.py` on origin/main. It checks the ledger chain, that
   the deterministic loop's last `loop_run` and its research run are both under 30 h old, that the
   committed report matches the ledger's report hash and covers every registered trial, and that
   the queue is the loop's latest output. The clock alone is never evidence: if it prints
   PREFLIGHT FAILED, do no research; post the failed checks in the conversation and stop.

## Research memory (persistent across cycles; read all of it every cycle)
- `research/hypotheses.json`: every hypothesis ever registered, with verdict and reasons.
- `ledger/research.jsonl`: every trial and verdict, hash-chained (never edited).
- `reports/research_task/*-review.md`: one review per cycle, including what was learned and
  which ideas were considered and set aside. Each cycle adds its own and never edits old ones.
- Never re-test a variant of a rejected family; a new idea must use different information.

## Division of labour (approved 2026-12-08)
Collector (3 h) gathers data; paper step (daily) trades the frozen book; the deterministic loop
(Sun 06:00 UTC) re-runs registered trials and coverage. This task only reviews, proposes and
tests NEW hypotheses; it does not repeat the loop's work. Priority: Solana / on-chain data the
collector has accumulated, then other genuinely distinct free data.

## Steps
1. Read `research/hypotheses.json`, `reports/research.json`, `reports/research_queue.md` and the
   last review in `reports/research_task/`. Write a short review of what failed and why.
2. Choose ONE hypothesis that is genuinely distinct from everything registered (priority:
   alternative market intelligence, Solana, on-chain), whose data is free and reachable now.
   If none is testable, say so and stop after the review.
   The task decides its own priority from the loop's queue (`reports/research_queue.md`: analyses
   due first, e.g. E4 once 90 days of Solana outcomes exist), then the research memory.
3. Pre-register it (commit 1). The hypothesis entry needs `families` and `distinctness`
   (`nearest_rejected`, and a justification of >= 150 chars naming the new information or mechanism).
   `python3 scripts/check_novelty.py origin/main` must pass before any research run.
4. Implement the signal with look-ahead tests; `python3 -m unittest discover -s tests` passes.
5. Fetch data (checksummed), run `python3 -m sharpstack research`, then `python3 -m sharpstack
   verify`, plus the pre-registered secondary checks.
6. Record the verdict in `research/hypotheses.json` (rejected stays rejected); if rejected, run
   `python3 scripts/check_novelty.py --record` to fingerprint the family; commit (commit 2).
7. Run `scripts/check_protected.py` and `scripts/check_novelty.py` (paste any REVIEW lines into the PR), push the branch, open a PR, post the 8-section report.

# Two-repository separation (governance option B, Matt 2026-12-10)

| | Core: `Sharpstack-alpha` (this repo) | Research: `sharpstack-research` |
|---|---|---|
| Holds | gates, promotion criteria, capital policy, budget, paper books, capital module, workflows, the authoritative research ledger | the research agent's hypotheses, `submissions/<name>/{submission.json, signal.py}`, its own append-only `ledger/trials.jsonl`, branch `core-snapshot` (written by the core) |
| Written by | Matt, and the core's own workflows | the weekly Claude research task |
| Claude research task access | **none** | read/write |

## How the separation is enforced (not by prompt)
1. **Claude session binding.** A Claude cloud session can reach only the repositories attached to it;
   any other repository is refused by Anthropic's proxy (observed 2026-12-10: "GitHub access to this
   repository is not enabled for this session"). The research task is created with the research
   repository only.
2. **Claude GitHub App installation scope (Matt's setting).** A session can try to attach more
   repositories (`add_repo`); that succeeds only for repositories the Claude GitHub App installation
   covers. With the installation limited to `sharpstack-research`, no Claude session can reach the
   core. Consequence: core changes by Claude need Matt to add the core to the installation
   temporarily, which is the intended human gate.
3. **Core treats submissions as untrusted code** (`sharpstack/sandbox.py`, `sharpstack/submissions.py`):
   static whitelist; execution only in a child with no network, uid `nobody`, a read-only copy of code
   and data without `.git`, empty environment, CPU/memory limits; output validated as data; the core's
   own engine, costs and gates evaluate it; the registered copy, not the research repo, is used later.
4. **Credentials.** One fine-grained token (Contents read/write on `sharpstack-research` only) in the
   `research-repo` environment, used only by two jobs that execute nothing from the research repo.
   The loop job that runs submissions has no secret (`tests/test_safety.py`).
5. **Statistics.** Every registered grid point is a counted trial. Submission families need 90 days
   after registration before they can qualify (prospective holdout), because the agent could see the
   whole archive. The research ledger must stay append-only between imports.

## Limits (stated plainly)
- Experiments the agent runs but never logs or submits cannot be counted; the append-only research
  ledger and the prospective holdout limit the damage, they do not remove it.
- The research task acts under Matt's GitHub identity inside the research repo; it could edit its own
  instructions there. That cannot affect the core's gates, criteria, limits or money paths.

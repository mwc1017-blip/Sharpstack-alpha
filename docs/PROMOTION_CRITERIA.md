# Promotion Criteria (DRAFT for Matt's approval)

Status: **draft, 2026-12-08. Not in force until Matt approves it** (approval = a commit that changes
"DRAFT" to "APPROVED" with his name and date, merged by him). Once approved, a criterion changes
only by the same route, and the old version stays in git history. Criteria are never loosened for
a strategy that is already being evaluated.

A strategy moves up one stage at a time. Every promotion is a ledger event that links to its
evidence. Every stage after 1 needs Matt's explicit approval. Meeting the criteria makes a
strategy eligible for promotion; it does not promote it.

## Stage 1 → 2: Research-qualified → forward paper (internal book + Alpaca paper)

All of the following, on data the strategy's design never saw:

| # | Criterion | Threshold |
|---|---|---|
| 1.1 | Pre-registration | Hypothesis, grid, benchmark and failure criteria committed before the first run (`research/hypotheses.json`, `docs/PHASE2.md`) |
| 1.2 | Walk-forward OOS Sharpe | ≥ 0.5, and above its own benchmark's Sharpe |
| 1.3 | Deflated Sharpe (gates v2.1) | ≥ 0.95 against the Monte Carlo bar over every trial ever registered |
| 1.4 | Excess over exposure-matched own benchmark | Deflated ≥ 0.95 |
| 1.5 | Random-selection null (where applicable) | Above 95th percentile |
| 1.6 | Holdout (evaluated once) | Sharpe > 0 |
| 1.7 | Cost stress | OOS Sharpe > 0 at 2x costs, and > 0 with a 1-day execution delay |
| 1.8 | Sample | ≥ 30 OOS round trips; ≥ 3 distinct profitable years or regimes |
| 1.9 | Drawdown | OOS max drawdown ≤ 60% (paper limits will be tighter) |
| 1.10 | Independent reproduction | The Verifier agent, in a fresh context from raw checksummed data, reproduces the report byte-for-byte and fails to break it |
| 1.11 | Executable venue | Every traded asset is tradable on the broker paper venue (for Alpaca: present in `/v2/assets`, `tradable: true`) |

## Stage 2 → 3: Forward paper → live readiness review

| # | Criterion | Threshold |
|---|---|---|
| 2.1 | Duration | ≥ 180 calendar days of forward paper decisions, **and** ≥ 30 round trips (whichever is later) |
| 2.2 | No contradiction of research | Forward mean daily return not significantly below the research OOS mean: one-sided block-bootstrap p ≥ 0.10 |
| 2.3 | Positive forward result | Forward Sharpe > 0 on the broker-paper account, net of its fills |
| 2.4 | Drawdown within expectation | Forward max drawdown ≤ the 95th percentile of research-period drawdowns over windows of the same length |
| 2.5 | Execution gap | Mean absolute fill gap, broker paper vs internal book, ≤ 25 bps per trade for BTC/ETH (≤ 75 bps for other assets). Broker paper P/L within 2 percentage points of internal per quarter |
| 2.6 | Operations | Zero unexplained reconciliation breaks. Missed scheduled runs ≤ 2%. Every halt has a written root cause. No manual trade or manual edit of any ledger |
| 2.7 | Data integrity | `python -m sharpstack verify` passes on every run; no unverified data used in a decision |

Honest limit: 180 days cannot prove an edge. A true Sharpe of 1.0 has a standard error of about
1.4 annualized over 180 days. Stage 2 therefore tests "no decay, no operational failure", not "edge
confirmed". The edge evidence is the research stage; the forward stage tries to catch what research missed.

## Stage 3 → 4: Live readiness review → live, small (bounded autonomy)

| # | Criterion |
|---|---|
| 3.1 | All Stage 2 criteria met and documented in one review report |
| 3.2 | Independent code review of the live adapter (a separate change), the kill switch and reconciliation, including a test against the broker's paper API with the live adapter's exact code |
| 3.3 | Capital policy (`docs/CAPITAL_POLICY.md`) approved, with an account cap Matt sets (proposed start: $1,000) |
| 3.4 | Live keys are created by Matt with trade-only permission (no transfer or withdrawal), IP-restricted where the broker allows it, and stored outside the repo and outside any AI agent's reach |
| 3.5 | **Matt's written authorization** naming: venue, strategy id, limits file SHA-256, account cap, start date |

## Stage 4 → 5: Scale

| # | Criterion |
|---|---|
| 4.1 | ≥ 90 days live at the current cap with criteria 2.2-2.6 still met (live vs internal book and broker paper) |
| 4.2 | Cap increases at most 2x per step, each a new approved limits file |
| 4.3 | Any cap above an absolute ceiling Matt sets in the capital policy needs a separate decision |

## Demotion (automatic, no approval needed to step down)

| Trigger | Action |
|---|---|
| Max drawdown or daily loss limit hit | Halt + flatten (configured); back to paper until a written root cause and Matt's resume |
| Unexplained reconciliation break | Halt without trading; human review |
| Forward drawdown beyond the research 99th percentile | Demote to paper |
| Stage 2.2 test fails at any later quarterly review | Demote to paper |
| Loss of 100% of the account cap since inception | The strategy's live programme ends; a restart is a new decision, not a top-up |

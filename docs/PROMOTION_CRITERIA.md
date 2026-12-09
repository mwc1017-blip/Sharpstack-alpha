# Promotion Criteria (DRAFT for Matt's approval)

Status: **draft, revision 2 (2026-12-08, after Matt's 16:45Z direction: 180 days accepted as a
minimum, not a sufficient condition; separate research and live risk limits; stress-tested costs).
Not in force until Matt approves it** (approval = a commit that changes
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
| 1.7 | Cost stress | OOS Sharpe > 0 at 2x **and** 3x modelled costs, and > 0 with a 1-day execution delay. Break-even cost multiple reported (the multiple at which OOS Sharpe reaches 0) and must be ≥ 3 |
| 1.7b | Venue cost structure | Net Sharpe > 0 under the target venue's real fee schedule and minimum order size at the proposed live cap (`scripts/capital_tiers.py`); orders lost to minimums ≤ 5% of orders |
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
| 2.8 | Statistical sufficiency | 180 days is the minimum, not the test. The forward record must also show probabilistic Sharpe vs 0 ≥ 0.80 on the broker-paper account. If not met at 180 days, observation continues; if not met by 365 days, the strategy goes back to research |
| 2.9 | Independent validation | The Verifier agent, in a fresh context, rebuilds the forward P/L from the hash-chained ledgers and broker fills alone and matches it to the cent; any mismatch is a reconciliation break |
| 2.10 | Measured execution costs | Costs are re-estimated from the forward record (broker-paper fill gaps and, where recorded, order-book spreads from `cex_books`), not taken from the model. Forward net Sharpe > 0 at the measured costs, at 2x them, and with the 95th-percentile observed slippage applied to every trade |

Honest limit: 180 days cannot prove an edge. A true Sharpe of 1.0 has a standard error of about
1.4 annualized over 180 days. Stage 2 therefore tests "no decay, no operational failure", not "edge
confirmed". The edge evidence is the research stage; the forward stage tries to catch what research missed.

## Risk limits: research allowances are not live limits

| | Research and paper (experimental) | Live (proposed, for Matt's approval) |
|---|---|---|
| Purpose | Measure the strategy honestly, including bad periods | Protect Matt's money |
| Drawdown | Research gate: OOS max drawdown ≤ 60% (criterion 1.9). Paper books: no halt below 60%, so a strategy's real drawdown profile is observed | Account halt and flatten at **20%** below the account's high-water mark (`max_drawdown_frac`); restart only by Matt after a written root cause |
| Daily loss | Recorded, no halt | Halt at **5%** of equity in one day (`max_daily_loss_frac`) |
| Position size | As designed by the strategy (up to 100% BTC) | ≤ 50% of the account in one asset; ≤ 100% gross; no leverage, no shorts |
| Capital | Notional, any size | Account cap set by Matt (proposal: start $1,000); nothing above the cap is ever deployed |
| After a loss | Continues | No automatic replenishment; no deposit within 30 days of a drawdown or daily-loss halt; losing the full cap ends that strategy's live programme |
| Who changes it | Pre-registered gate changes, versioned (CLAUDE.md rule 5) | Only Matt, by approving a new limits file whose SHA-256 the code checks |

A strategy whose research drawdown (say 45%) is far above the live limit (20%) will be halted by
the live limit in an ordinary bad stretch. Criterion 3.6 makes that explicit before going live.

## Stage 3 → 4: Live readiness review → live, small (bounded autonomy)

| # | Criterion |
|---|---|
| 3.1 | All Stage 2 criteria met and documented in one review report |
| 3.2 | Independent code review of the live adapter (a separate change), the kill switch and reconciliation, including a test against the broker's paper API with the live adapter's exact code |
| 3.3 | Capital policy (`docs/CAPITAL_POLICY.md`) approved, with an account cap Matt sets (proposed start: $1,000) |
| 3.4 | Live keys are created by Matt with trade-only permission (no transfer or withdrawal), IP-restricted where the broker allows it, and stored outside the repo and outside any AI agent's reach |
| 3.5 | **Matt's written authorization** naming: venue, strategy id, limits file SHA-256, account cap, start date |
| 3.6 | Live-limit fit | Replaying the research and forward record under the live limits (20% drawdown halt, 5% daily loss) still gives net Sharpe > 0; the expected number of halts per year is stated in the review |
| 3.7 | Zero exposure until then | No real capital, live key or live order exists before 3.1-3.6 are met and 3.5 is signed. No automatic replenishment at any stage |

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

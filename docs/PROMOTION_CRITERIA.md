# Promotion Criteria (APPROVED, revision 3)

Status: **APPROVED by Matt, 2026-12-10 13:17Z ("I accept the revised promotion criteria and capital
policy, including your documented statistical objections"), revision 3; in force when he merges it.
PROVISIONAL governance thresholds: chosen as policy, not statistically optimised parameters; not an
authorization for live trading.** Changes follow the same route (a commit with Matt's name and date, merged by him). Once
approved, a criterion changes only by the same route; old versions stay in git history. Criteria
are never loosened for a strategy already under evaluation. Revision 2 is in git history.

A strategy moves up one stage at a time. Every promotion is a ledger event linking its evidence.
Every stage after 1 needs Matt's explicit approval. Meeting criteria makes a strategy eligible; it
does not promote it. **No stage transition is automatic, and nothing moves from paper to live
without Matt's separate written authorization.**

Stages: 1 research → 2 forward paper → **3 shadow execution (new)** → 4 live readiness review →
5 live, small → 6 scale.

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
| 1.7 | Cost stress | OOS Sharpe > 0 at 2x **and** 3x modelled costs. Break-even cost multiple (where OOS Sharpe reaches 0) ≥ 3 |
| 1.7a | Execution delay matched to horizon | OOS Sharpe > 0 with the decision filled one decision interval late, at the strategy's own bar: 1 hour for hourly signals, 1 day for daily, 1 day **and** 1 week for weekly rebalancers. Also reported at half that delay |
| 1.7b | Venue cost structure | Net Sharpe > 0 under the target venue's real fee schedule and minimum order size at the proposed live cap (`scripts/capital_tiers.py`); orders lost to minimums ≤ 5% of orders |
| 1.8 | Effective independent observations and power | n_eff = independent bets after adjusting for overlapping holdings and cross-asset correlation (reported with its method), ≥ 30 round trips as a floor. n_eff must give ≥ 80% power at one-sided α = 0.05 to detect **half** the strategy's OOS Sharpe (shrinkage for selection). ≥ 3 distinct profitable years or regimes |
| 1.8b | Net benchmark-relative return | Annualised excess return over the exposure-matched own benchmark > 0 after realistic venue costs (1.7b), with its 90% block-bootstrap interval reported; the lower bound must exceed 0 |
| 1.9 | Drawdown | Historical research max drawdown ≤ **30%** (OOS and holdout). A strategy-specific exception needs Matt's written approval naming the strategy and the figure |
| 1.10 | Independent reproduction | The Verifier agent, in a fresh context from raw checksummed data, reproduces the report byte-for-byte and fails to break it |
| 1.11 | Executable venue | Every traded asset is tradable on the broker paper venue (for Alpaca: present in `/v2/assets`, `tradable: true`) |

## Stage 2 → 3: Forward paper → shadow execution

| # | Criterion | Threshold |
|---|---|---|
| 2.1 | Duration | ≥ 180 calendar days of forward paper decisions, **and** ≥ 30 round trips (whichever is later) |
| 2.2 | Decay check (reported, never pass evidence) | Forward vs research OOS mean, with interval. Failing to reject a difference is **not** evidence that forward performance matches research; only 2.8 counts as positive evidence. A significant shortfall (one-sided p < 0.05) sends the strategy back to research |
| 2.3 | Positive forward result | Forward excess return over the own benchmark > 0 on the broker-paper account, net of its fills |
| 2.4 | Drawdown within expectation | Forward max drawdown ≤ the 95th percentile of research-period drawdowns over windows of the same length |
| 2.5 | Execution gap | Mean absolute fill gap, broker paper vs internal book, ≤ 25 bps per trade for BTC/ETH (≤ 75 bps for other assets). Broker paper P/L within 2 percentage points of internal per quarter |
| 2.6 | Operations | Zero unexplained reconciliation breaks. Missed scheduled runs ≤ 2%. Every halt has a written root cause. No manual trade or manual edit of any ledger |
| 2.7 | Data integrity | `python -m sharpstack verify` passes on every run; no unverified data used in a decision |
| 2.8 | Statistical evidence (target) | Forward probabilistic Sharpe of excess returns over the own benchmark ≥ **0.95**, with multiple-testing control across every strategy in forward evaluation at the same time (Bonferroni on α = 0.05) and across repeated looks (pre-registered look schedule with α-spending, so checking monthly does not inflate false passes). 180 days is the minimum; observation continues while the strategy is not contradicted (2.2), up to 3 years, then it returns to research |
| 2.9 | Independent validation | The Verifier agent, in a fresh context, rebuilds the forward P/L from the hash-chained ledgers and broker fills alone and matches it to the cent; any mismatch is a reconciliation break |
| 2.10 | Measured execution costs | Costs are re-estimated from the forward record (broker-paper fill gaps and, where recorded, order-book spreads from `cex_books`), not taken from the model. Forward net Sharpe > 0 at the measured costs, at 2x them, and with the 95th-percentile observed slippage applied to every trade |

Honest limit (computed, daily data): over 180 days a forward PSR of 0.95 needs a realised annualised
excess Sharpe of about 2.34. A strategy with a true Sharpe of 1.0 passes at 180 days only 17% of the
time and needs about 6.2 years for 80% power; true 2.0 needs about 1.5 years. So 2.8 is a high bar
that most real edges reach only after a long forward record, and that a lucky weak strategy can still
clear; the look schedule and Bonferroni control limit that.

## Stage 3 → 4: Shadow execution → live readiness review (new)

Shadow execution: the strategy runs on the production schedule with real-time market data and builds
real orders for the target venue, which are recorded and never sent. Each would-be order is priced
against the venue's live quote or order book at decision time (and on Solana, a Jupiter quote).

| # | Criterion | Threshold |
|---|---|---|
| S.1 | Duration | ≥ 30 days and ≥ 30 would-be orders, at the proposed live account size |
| S.2 | Executability | ≥ 95% of would-be orders valid at the venue (minimum size, tick/lot size, tradable asset) |
| S.3 | Measured costs | Median and 95th-percentile shadow slippage vs the cost model; forward net excess > 0 when the measured costs replace the model |
| S.4 | Operations | Zero unexplained breaks; every missed decision explained; kill switch and halt tested once on the shadow account |
| S.5 | Live-limit fit | Replay of research, forward and shadow records under the live limits (capital policy §2) gives net excess > 0 and states the expected halts per year |

## Risk limits: research allowances are not live limits

| | Research and paper (experimental) | Live (proposed, for Matt's approval) |
|---|---|---|
| Purpose | Measure the strategy honestly, including bad periods | Protect Matt's money |
| Drawdown | Research gate: max drawdown ≤ 30% unless Matt approves an exception (criterion 1.9). Paper books: no halt, so a strategy's real drawdown profile is observed | Account halt and flatten at **10%** below the account's high-water mark (`max_drawdown_frac`); no automatic resumption: restart only by Matt after a written root cause |
| Daily loss | Recorded, no halt | Halt at **2%** of equity in one day (`max_daily_loss_frac`); no automatic resumption |
| Position size | As designed by the strategy (up to 100% BTC) | ≤ 50% of the account in one asset; ≤ 100% gross; no leverage, no shorts, no margin |
| Capital | Notional, any size | Initial experimental capital $100–$250, subject to feasibility and Matt's separate written approval; nothing above the cap is ever deployed |
| After a loss | Continues | No automatic replenishment; no deposit within 30 days of a drawdown or daily-loss halt; losing the full cap ends that strategy's live programme |
| Who changes it | Pre-registered gate changes, versioned (CLAUDE.md rule 5) | Only Matt, by approving a new limits file whose SHA-256 the code checks |

The live limits are tight for crypto. Measured on BTC daily closes 2020-01 to 2026-12 (6.9 years): a
2% daily-loss halt triggers on 17.3% of days at 100% BTC exposure, 6.3% at 50% and 1.1% at 25%; a
10% drawdown halt (counted from each new high-water mark) triggers 86, 28 and 7 times. A live
strategy therefore has to be sized to the limits (about 25% BTC-equivalent volatility or less), and
S.5 / 3.6 state its expected halts per year before Matt decides.

## Stage 4 → 5: Live readiness review → live, small (bounded autonomy)

| # | Criterion |
|---|---|
| 3.1 | All Stage 2 and shadow criteria met and documented in one review report |
| 3.1b | Independent reproduction and verification: the Verifier agent in a fresh context, and a deterministic rebuild from checksummed data and hash-chained ledgers alone, reproduce research, forward and shadow results; any mismatch blocks |
| 3.2 | Independent code review of the live adapter (a separate change), the kill switch and reconciliation, including a test against the broker's paper API with the live adapter's exact code |
| 3.3 | Capital policy (`docs/CAPITAL_POLICY.md`) approved; initial experimental capital $100–$250 only if feasible at that size (1.7b at that size) and approved separately in writing |
| 3.4 | Live keys are created by Matt with trade-only permission (no transfer or withdrawal), IP-restricted where the broker allows it, and stored outside the repo and outside any AI agent's reach |
| 3.5 | **Matt's written authorization** naming: venue, strategy id, limits file SHA-256, account cap, start date |
| 3.6 | Live-limit fit | Replaying the research and forward record under the live limits (10% drawdown halt, 2% daily loss) still gives net Sharpe > 0; the expected number of halts per year is stated in the review |
| 3.7 | Zero exposure until then | No real capital, live key or live order exists before 3.1-3.6 are met and 3.5 is signed. No automatic replenishment at any stage |

## Stage 5 → 6: Scale

| # | Criterion |
|---|---|
| 4.1 | ≥ 90 days live at the current cap with criteria 2.2-2.6 still met (live vs internal book and broker paper) |
| 4.2 | Cap increases at most **50%** per step, each a new approved limits file; never automatic |
| 4.3 | Any cap above an absolute ceiling Matt sets in the capital policy needs a separate decision |

## Demotion (automatic, no approval needed to step down)

| Trigger | Action |
|---|---|
| Max drawdown or daily loss limit hit | Halt + flatten (configured); back to paper until a written root cause and Matt's resume; never automatic |
| Unexplained reconciliation break | Halt without trading; human review |
| Forward drawdown beyond the research 99th percentile | Demote to paper |
| Stage 2.2 test fails at any later quarterly review | Demote to paper |
| Loss of 100% of the account cap since inception | The strategy's live programme ends; a restart is a new decision, not a top-up |

## Methodological notes on revision 3 (raised before approval)

1. **Forward PSR ≥ 0.95 is mostly a time requirement.** Over 180 days it needs a realised excess
   Sharpe of about 2.34. Real edges with a Sharpe of about 1 usually need years of forward data.
   Expect long observation periods; this is a deliberate trade of speed for confidence.
2. **A 30% research drawdown cap removes most long-only crypto designs.** BTC buy-and-hold fell more
   than 75% in 2021–22. Strategies that pass will mostly be partly in cash, hedged or low-exposure.
   This is consistent with the 10% live halt, but it narrows the search.
3. **The live halts are tight relative to crypto volatility.** At 50% BTC exposure, a 2% daily-loss
   halt fires on about 6% of days. Live strategies must be sized to the limits, not the reverse.
   Without automatic resumption, each halt waits for Matt.
4. **n_eff is estimated, not observed.** Its method (overlap and correlation adjustment) is reported
   with every candidate, and the more conservative estimate is used.

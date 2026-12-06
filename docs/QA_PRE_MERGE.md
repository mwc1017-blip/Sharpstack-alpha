# Pre-merge QA for PR 1 (2026-12-06)

Matt's eight checks, each with the command that produced the evidence. Every number below was
printed by a script in this repo on the checksummed data (manifest digest
`43643aa8…`, 44,079 daily files, latest complete close 2026-12-04).

## Verdict

The research result stands: **no family passes, and none shows excess return over BTC
buy-and-hold.** QA found five defects; all are fixed, covered by regression tests, and disclosed
in `ledger/research.jsonl` notes. None changed a verdict. One methodology issue (the luck bar)
needs Matt's decision because it is a gate change.

| # | Defect found | Effect | Fix |
|---|---|---|---|
| 1 | 35% alt cap applied to BTC-only strategies (found before QA) | BTC benchmark held 35% BTC | Majors capped at 100% |
| 2 | Real >4x crashes (LUNA 2022-05, FTT 2022-11, OM 2025-04) treated as bad data | Held positions stayed marked at pre-crash prices | Crash bars mark longs at min(close, last mark); exits allowed |
| 3 | A partly published latest day made unpublished symbols look delisted | Spurious forced exits on the newest bar | Trailing day dropped if <95% of symbols published |
| 4 | With an execution delay, daily-deciding strategies never filled | Stress test only | Decision queue |
| 5 | Paper fills priced at the daily open, which is before a 04:30 run | A late run could fill at an earlier price | Forward engine v2: fills at the first whole-hour open after the decision time |

## 1. Independent reproduction of Sharpe and deflated Sharpe

`python3 scripts/qa_independent_stats.py` (numpy, own formulas, not `sharpstack/stats.py`):

| Family | Sharpe engine / independent | PSR(0) engine / independent | DSR engine / independent |
|---|---|---|---|
| breakout | 1.0511 / 1.0511 | 0.9942 / 0.9942 | 0.3937 / 0.3937 |
| tsmom_btc | 1.1376 / 1.1376 | 0.9975 / 0.9975 | 0.4747 / 0.4747 |
| xs_mom | 0.8511 / 0.8511 | 0.9810 / 0.9810 | 0.2232 / 0.2232 |
| xs_rev | 0.0933 / 0.0933 | 0.5897 / 0.5897 | 0.0047 / 0.0047 |

Also: research re-run in a scratch copy gives a byte-identical `research.json`
(sha256 `43b6c258…`); `scripts/crosscheck_btc.py` recomputes the BTC benchmark from the CSV
without engine code (Sharpe 1.006, total return 11.558x, 2,161 days, both sides equal).

## 2. Does the expected-max-Sharpe bar account for sample length and correlation?

**Sample length: yes, implicitly** (the cross-trial SR dispersion is measured on 2,526 days).
**Correlation: no.** The engine treats the 60 trials as independent and uses their cross-sectional
SR spread, which also contains real differences between families. Trials are highly correlated
(mean pairwise correlation 0.70; eigenvalue effective count 1.9), so the bar is too strict.

| Expected max Sharpe under the null (annualized) | Value |
|---|---|
| Engine (Bailey/Lopez de Prado, N=60, cross-trial variance) | 1.163 |
| N_eff=1.9, cross-trial variance | 0.258 |
| N=60, analytic 1/T variance | 0.892 |
| N_eff, analytic 1/T variance | 0.198 |
| **Monte Carlo: joint block bootstrap of all 60 demeaned trials (keeps correlation, autocorrelation, length), 500 reps** | **0.429** (95th pct 1.009) |

Under the Monte Carlo bar the DSR (probability Sharpe > 0 after selection) is 0.96 for
tsmom_btc, 0.93 breakout, 0.85 xs_mom, 0.21 xs_rev. **That only says they beat cash.** The
question that matters is excess over BTC buy-and-hold, with the same Monte Carlo null built on
excess returns (bar 0.520):

| Family | Excess Sharpe vs BTC | PSR(0) | DSR (MC) |
|---|---|---|---|
| breakout | -0.154 | 0.354 | 0.051 |
| tsmom_btc | -0.296 | 0.240 | 0.025 |
| xs_mom | 0.210 | 0.696 | 0.225 |
| xs_rev | -0.894 | 0.015 | 0.000 |

So the honest reading does not change: the trend rules carry crypto beta with smaller drawdowns,
not alpha. Recommendation (needs Matt, because gates were pre-registered): replace the DSR gate
with the Monte Carlo bar, and add an excess-over-benchmark DSR gate. Neither would qualify any
current family.

## 3. Listing and delisting dates, execution timing, missing data

`python3 scripts/qa_data_audit.py` (full output in `reports/qa/data_audit.json`):

- Calendar: 2017-08-17 to 2026-12-04, no missing calendar days; 2026-12-05 dropped as incomplete.
- Delisted symbols in the archive: 196 (2018: 2, 2019: 2, 2020: 6, 2021: 3, 2022: 24, 2023: 15,
  2024: 40, 2025: 51, 2026: 53). 56 of them were in the tradable top-30 universe at some point.
  Their median return over their last 30 trading days was -40% (10th percentile -82%): the
  backtest holds those declines because the bars exist. A position still held after the last bar
  exits at the last close minus 5%; stress at 50% and 100% haircuts changes OOS Sharpe by at most 0.07.
- Listing: a symbol enters the universe only after 90 good daily bars, so first-day spikes are excluded.
- Internal gaps: 15 symbols, 652 missing days in total (FTTUSDT 310, CVCUSDT 153, VENUSDT 87, ...).
  Orders on missing bars fail and retry; positions keep their last mark.
- Bar-quality flags: 3 zero-volume bars, 26 >4x jumps (crashes such as LUNA/FTT/OM, and
  redenominations such as QUICK/BNX/SUN). See defect 2.
- Binance's 2025 switch to microsecond timestamps: BTC has every day from 2024-12-25 to 2025-01-07.
- Execution timing: the backtest fills at the next daily open after the decision close. For
  universe members, |next open / previous close - 1| has median 0.008%, 99th percentile 0.18%,
  max 1.45% (n = 11,006), so the open is effectively the decision-time price in a 24/7 market.
  The forward engine is stricter (defect 5).
- Daily vs hourly archive reconciliation (BTCUSDT 2026-12-03 and 2026-12-04): open, high, low,
  close match exactly; quote volume matches to the cent.

## 4. Spreads, costs and slippage stress

`python3 scripts/qa_stress.py` (walk-forward picks held fixed; OOS Sharpe):

| Scenario | breakout | tsmom_btc | xs_mom | xs_rev |
|---|---|---|---|---|
| base | 1.05 | 1.14 | 0.85 | 0.09 |
| all costs x0.5 | 1.10 | 1.18 | 0.92 | 0.19 |
| all costs x2 | 0.96 | 1.05 | 0.70 | -0.09 |
| all costs x3 | 0.86 | 0.97 | 0.56 | -0.27 |
| spread x3 | 1.03 | 1.13 | 0.82 | 0.02 |
| impact coefficient x3 | 1.00 | 1.12 | 0.72 | -0.00 |
| fee 25 bps/side | 1.01 | 1.07 | 0.79 | -0.01 |
| fill 1 day later | **0.58** | 1.19 | 0.65 | 0.15 |
| delisting haircut 50% | 1.04 | 1.14 | 0.85 | 0.06 |
| delisting haircut 100% | 1.02 | 1.14 | 0.85 | 0.02 |
| costs x2 + 1-day delay + 50% haircut | **-0.06** | 1.10 | 0.51 | -0.07 |

Breakout depends on fast execution; BTC trend is robust to every scenario (it trades about 10
times a year). Spread is a liquidity-tier estimate because daily bars carry no quotes.

## 5. Can GitHub Actions incur charges?

- The workflow uses only GitHub-hosted `ubuntu-latest`, no secrets, no paid actions, no artifacts
  (the ledger is committed). Cache use is about 182 MB (`du -sh data/raw`) against a free 10 GB per repo.
- Per GitHub's [Actions billing docs](https://docs.github.com/en/billing/managing-billing-for-github-actions/about-billing-for-github-actions):
  a GitHub Free personal account gets $12 of included compute a month for private repos
  (about 2,000 Linux minutes at $0.006/min), cache has its own 10 GB per repo, and "usage is
  blocked once you consume the included compute usage" when there is no payment method.
  If a payment method is on file, extra use is billed unless a budget stops it.
- Estimate: one run a day at 5 to 15 minutes is roughly 150 to 450 minutes a month, inside the
  allowance. `timeout-minutes: 45` caps a runaway job at 45 minutes.
- **What I could not check:** this session cannot read Matt's billing settings. Matt should
  confirm in GitHub Settings > Billing that either no payment method is on file, or an Actions
  budget of $0 with "stop usage when budget limit is reached" is set.

## 6. Idempotent retries and missed runs

Forward engine v2 (`sharpstack/paper.py`), tested in `tests/test_paper.py`:

- Every write is keyed: one decision per (strategy, close), one fill per (order, symbol), one
  mark per (strategy, date), one `missed_run` per day. Two retries of the same run add no
  decisions, fills or marks (`test_retry_is_idempotent`).
- Days with no run are recorded as `missed_run`; rebalance closes that were not decided in time
  are recorded as `decision_missed`; a run more than 30 hours after the newest close does not
  trade on it (`test_missed_runs_are_flagged_and_never_traded_late`).
- Fills use the first whole-hour open after the decision timestamp, from the 1h archive that is
  published the next day (`test_fill_is_after_decision_never_before`).
- The ledger chain is verified before any write; a tampered ledger stops the run
  (`test_tampered_ledger_refuses`). The workflow also verifies before and after.
- `concurrency: paper-step` stops two runs from writing at once; push retries merge, never force.
- A book cannot be re-frozen once it has taken a decision (`test_book_cannot_be_refrozen_after_a_decision`).
  Book v1 (frozen 02:30 UTC) was superseded by v2 at 02:49 UTC before any decision; the reason
  is in the ledger.

## 7. No live-trading credentials or execution capability

`tests/test_safety.py` runs on every CI run and every paper step:
- no API-key, secret, signing, wallet-key, order-endpoint or trading-SDK code in `sharpstack/`
  or `scripts/`; no POST/PUT/DELETE network calls;
- network hosts limited to `data.binance.vision` and its S3 endpoint;
- no secret patterns (AWS, GitHub, OpenAI-style, private keys, Slack, Solana secret keys) in any tracked file;
- workflows reference no `secrets.`.
There is no order-placing code path to disable: the system only reads public archive files.

## 8. Test results and outstanding limitations

`python3 -m unittest discover -s tests -v`: **27 tests, 27 passed, 0 failed, 0 skipped.**
Core engine, ledger, look-ahead canary, universe and stats 17; forward engine 6 (named above); safety 4.

Outstanding limitations:
1. Daily bars only for research: spreads are estimated by liquidity tier; intraday stops are not modelled.
2. Costs are sized for a $100k account; capacity above that is not assessed.
3. One venue (Binance spot). US persons cannot trade on binance.com; results describe the asset
   class, not an account Matt can open.
4. Research runs have the kill switch off so folds can be sliced; the paper book has it on (40%).
   All four families would have tripped it in the OOS period.
5. Holdout is one year, in a falling market. It cannot qualify anything alone.
6. The DSR gate is mis-specified (section 2) until Matt approves a change.
7. The paper book has no decisions yet: the first one is at the close of 2026-12-06, the first
   fill at about 05:00 UTC on 2026-12-07, recorded by the 2026-12-08 run.
8. Billing settings could not be inspected from here (section 5).

## Update: gates v2 applied (2026-12-06, approved by Matt)

`config/gates.json` v2: the DSR bar is now the stdlib joint block-bootstrap Monte Carlo
(`stats.mc_expected_max_sr`, 500 reps, 20-day blocks), plus an excess-over-`bench_btc_hold` DSR
gate. Research run `1a0380f77daf8eff`: bar 0.454 (numpy QA script 0.429; the difference is
Monte Carlo noise and sampling length), excess bar 0.533 (QA 0.520). DSR: tsmom_btc 0.954,
breakout 0.924, xs_mom 0.833, xs_rev 0.190. Excess DSR: 0.024, 0.047, 0.215, 0.000. Still 0 of 4
qualified. Grid entries may no longer be removed, so every registered trial stays in the bootstrap.

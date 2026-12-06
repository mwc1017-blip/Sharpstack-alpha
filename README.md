# SharpStack Alpha

A deterministic quantitative research and **simulated** trading system. Its job is to find out
whether a real, cost-surviving statistical edge exists before any capital is involved. It has no
live-order code, no wallet, no keys and no paid dependencies (Python standard library only).

## First result (research run `1a0380f77daf8eff`, gates v2, data through 2026-12-04)

**No strategy passed the pre-registered gates. No edge has been demonstrated.**

Market: Binance spot USDT pairs, daily bars, point-in-time top-30 liquidity universe including
later-delisted coins (698 symbols, 44,079 checksum-verified files). Walk-forward out-of-sample
(OOS) 2019-12-31 to 2025-11-30 (12 folds, expanding train window). Holdout 2025-12-01 onward,
evaluated once. All figures net of modelled fees, spread, impact and latency.

| Family | OOS Sharpe | 95% CI | OOS max DD | Deflated SR | Excess Sharpe vs BTC | Excess DSR | Holdout Sharpe | Holdout return | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| tsmom_btc (BTC above SMA) | 1.14 | 0.16 to 1.97 | 58.8% | 0.95 | -0.30 | 0.02 | 0.60 | +13.0% | rejected: excess DSR |
| breakout (Donchian, alts) | 1.05 | 0.11 to 1.91 | 50.6% | 0.92 | -0.15 | 0.05 | 0.34 | +5.9% | rejected: DSR, excess DSR |
| xs_mom (cross-sectional momentum) | 0.85 | -0.07 to 1.63 | 71.8% | 0.83 | 0.21 | 0.22 | 0.56 | +17.4% | rejected: DSR, excess DSR, < BTC, DD |
| xs_rev (short-term reversal) | 0.09 | -0.59 to 0.84 | 98.5% | 0.19 | -0.89 | 0.00 | -1.39 | -70.0% | rejected: 9 gates |
| *bench: BTC buy and hold* | 1.01 | 0.20 to 1.84 | 76.6% | | | | -1.20 | -49.6% | |
| *bench: equal-weight top 30* | 0.55 | -0.19 to 1.34 | 88.0% | | | | -1.22 | -59.8% | |

How to read it:
- Gates v2 (approved by Matt 2026-12-06 after QA): the luck bar is a correlation-aware Monte Carlo
  estimate of the best of 60 trials' Sharpe under the null (0.45 annualized; v1's 1.16 treated the
  trials as independent), and a second gate requires the same test on excess return over BTC
  buy-and-hold. BTC trend now clears the first (0.95) but its excess Sharpe over BTC is -0.30.
- Trend rules (tsmom_btc, breakout) did not beat BTC buy-and-hold on return per unit risk with any
  confidence (one-sided block-bootstrap p-values for mean daily excess return over BTC: 0.84 and 0.68; nowhere near significant).
  What they did do is cut drawdowns: 59% and 51% vs 77% OOS, and a positive holdout year while BTC
  fell 50%. That is risk control, not alpha, and it rests on one bear year.
- Short-term reversal loses badly after costs (2,068 round trips).
- Pre-merge QA (`docs/QA_PRE_MERGE.md`) reproduced every number independently, found and fixed
  five defects (none changed a verdict), and showed that the deflated-Sharpe bar ignores trial
  correlation. With a correlation-aware Monte Carlo bar the trend rules do beat cash, but their
  excess Sharpe over BTC buy-and-hold is negative (-0.30 tsmom_btc, -0.15 breakout).
- Full detail: `reports/research.json`, `reports/dashboard.html`. Superseded runs are kept in
  `reports/superseded/` and in the ledger.

## Verify it yourself

```bash
python3 -m sharpstack fetch --daily-from 2026-12-01   # ~44k files, each checked against Binance's SHA-256
python3 -m sharpstack research                        # ~30 s; reproduces reports/research.json byte for byte
python3 -m sharpstack verify                          # ledger hash chains, data digest, report hash
python3 scripts/crosscheck_btc.py                     # BTC benchmark recomputed without engine code
python3 -m unittest discover -s tests
```
On a home machine set `SHARPSTACK_BINANCE_BASE=https://data.binance.vision`.

## Components

| Component | File | Deterministic? |
|---|---|---|
| Market data + checksum verification | `sharpstack/data.py` | yes |
| Data-quality gates, point-in-time universe, look-ahead-proof `View` | `sharpstack/market.py` | yes |
| Strategy grid (pre-registered, 60 trials) and benchmarks | `sharpstack/strategies.py` | yes |
| Cost model: fee, spread tier, sqrt impact, latency, ADV cap | `sharpstack/costs.py` | yes |
| Simulated execution, accounting, risk limits, kill switch | `sharpstack/engine.py` | yes |
| Walk-forward, holdout, random-selection null, deflated Sharpe, verdicts | `sharpstack/research.py`, `stats.py` | yes |
| Forward paper trading (frozen book, replay-consistency check) | `sharpstack/paper.py` | yes |
| Hash-chained signal/trade ledger | `sharpstack/ledger.py`, `ledger/*.jsonl` | yes |
| Dashboard | `sharpstack/dashboard.py` -> `reports/dashboard.html` | yes |
| Hypothesis proposals / independent review (AI) | `.claude/agents/researcher.md`, `verifier.md` | no; never in the trade path |

Biases handled: look-ahead (strategies only see a `View` that raises on future access; a test
perturbs all future bars and asserts identical past signals), survivorship (universe rebuilt each
day from all pairs ever listed; delisted holdings force-exit at last close minus 5%), overfitting
(pre-registered grid and gates, committed before the first run; walk-forward selection; deflated
Sharpe over every trial; random-selection null), cherry-picking (every trial and verdict in the
ledger; losers kept).

Modelling limits, stated plainly: daily bars only, so spread is a liquidity-tier estimate (no quote
data) and intraday stops are not modelled; costs are sized for a $100k account; research runs have
the kill switch off so folds can be sliced (the paper book has it on at 40% drawdown).

## Two systems

**Forward Validation Engine** (`sharpstack/paper.py`, `ledger/paper.jsonl`). Book v2 frozen
2026-12-06T02:49:59Z: the holdout pick of every family, all labelled `experimental` because none
qualified, plus three benchmarks; $100k each; kill switch at 40% drawdown. Decisions are stamped
with the run's wall-clock time; fills use the first whole-hour open after that time from the 1h
archive; missed runs and missed decisions are recorded, never back-filled with trades. Runs daily
at 04:30 UTC once PR 1 is merged (`.github/workflows/paper-step.yml`).

**Continuous Alpha Discovery Engine** (`docs/DISCOVERY_ROADMAP.md`, `research/hypotheses.json`,
`ledger/research.jsonl`). Fundamentally different hypotheses (funding crowding, positioning, taker
flow, listing effects, prediction-market calibration, Solana launches, order-book imbalance), each
pre-registered with a small grid; every configuration ever tested counts toward the deflated Sharpe.

See `docs/AUDIT_PUMPGROK.md` and `docs/DATA_AND_INTEGRATIONS.md` for the audit and the source survey.

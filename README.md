# SharpStack Alpha

A deterministic quantitative research and **simulated** trading system. Its job is to find out
whether a real, cost-surviving statistical edge exists before any capital is involved. It has no
live-order code, no wallet, no keys and no paid dependencies (Python standard library only).

## First result (research run `c7df744a94a30511`, gates v2.1, data through 2026-12-04)

**No strategy passed the pre-registered gates. No edge has been demonstrated.**

Market: Binance spot USDT pairs, daily bars, point-in-time top-30 liquidity universe including
later-delisted coins (698 symbols, 44,079 checksum-verified files). Walk-forward out-of-sample
(OOS) 2019-12-31 to 2025-11-30 (12 folds, expanding train window). Holdout 2025-12-01 onward,
evaluated once. All figures net of modelled fees, spread, impact and latency.

| Family | Own benchmark | OOS Sharpe | OOS max DD | Deflated SR | Avg exposure | Excess Sharpe vs matched benchmark | Excess DSR | Excess Sharpe vs BTC hold (ref.) | Holdout Sharpe | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| tsmom_btc (BTC above SMA) | BTC hold | 1.14 | 58.8% | 0.95 | 58% | 0.42 | 0.21 | -0.30 | 0.60 | rejected: excess DSR |
| breakout (Donchian, alts) | EW universe | 1.05 | 50.6% | 0.92 | 46% | 0.87 | 0.62 | -0.15 | 0.34 | rejected: DSR, excess DSR |
| xs_mom (cross-sectional momentum) | EW universe | 0.85 | 71.8% | 0.83 | 63% | 0.74 | 0.49 | 0.21 | 0.56 | rejected: DSR, excess DSR, DD |
| xs_rev (short-term reversal) | EW universe | 0.09 | 98.5% | 0.19 | 99% | -1.16 | 0.00 | -0.89 | -1.39 | rejected: 8 gates |
| *bench: BTC buy and hold* | | 1.01 | 76.6% | | 100% | | | | -1.20 | |
| *bench: equal-weight top 30* | | 0.55 | 88.0% | | 100% | | | | -1.22 | |

How to read it:
- Gates v2.1. The luck bar is a correlation-aware Monte Carlo estimate of the best of 60 trials'
  Sharpe under the null (0.45 annualized; v1's 1.16 treated the trials as independent). On
  simulated no-edge data with correlated, autocorrelated, fat-tailed trials its false-positive
  rate was 2.5-8% against a 5% target (`reports/qa/mc_calibration.json`).
- Each family is judged against its own benchmark, scaled to its average exposure: a BTC timing
  rule that is 58% invested is compared with 58% BTC plus 42% cash, not with 100% BTC. On that
  basis every trend rule shows positive excess (0.42 to 0.87), but none clears the luck bar for
  excess return across 60 trials (0.75): excess DSR 0.21 to 0.62, needed 0.95.
- What the trend rules did do is cut drawdowns (59% and 51% vs 77% for BTC) and stay positive in a
  holdout year where BTC fell 50%. That is risk control, not demonstrated alpha, and it rests on
  one bear year.
- Short-term reversal loses badly after costs (2,068 round trips).
- Verdicts under gates v1 and v2 are kept in the ledger and in `reports/superseded/`; v2.1 changes
  only the benchmarks (see `config/gates.json`). The original four families will not be tuned
  further.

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

Capital management (simulation only, roadmap to bounded live operation): `docs/CAPITAL_MANAGEMENT.md`, `sharpstack/capital/`.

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

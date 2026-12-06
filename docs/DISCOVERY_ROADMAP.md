# Continuous Alpha Discovery Engine: roadmap

Two systems, two records:

| | Forward Validation Engine | Continuous Alpha Discovery Engine |
|---|---|---|
| Purpose | Prove or disprove frozen strategies on data that did not exist when they were frozen | Find new hypotheses worth freezing |
| Record | `ledger/paper.jsonl`, `paper/config.json`, `paper/books/` | `ledger/research.jsonl`, `research/hypotheses.json`, `reports/research.json` |
| Changes | Never. A new strategy goes into a NEW book; old books keep running or are closed with a ledger event | Every run appends; every configuration ever tested is a counted trial |
| Who can promote | Matt only, after the gates pass | n/a |

## Rules for discovery

1. **One hypothesis = one mechanism.** Each entry in `research/hypotheses.json` states who is on the
   other side of the trade and why the effect should persist, before any data is looked at.
2. **Small grids.** At most about 12 configurations per hypothesis, declared in the same commit as
   the hypothesis. More combinations only lower every deflated Sharpe.
3. **Cumulative trial count.** `research.py` counts every configuration ever registered in
   `ledger/research.jsonl`, including ones later dropped. Nothing leaves the count.
4. **Same gates, plus the right benchmark.** Each hypothesis names its benchmark and is also
   judged on excess return over it (the first QA showed the trend rules beat cash but not BTC).
5. **No unbiased history, no backtest.** Where free history is survivorship-biased (memecoins,
   DEX pools, wallets), the first step is a forward recorder that logs every observation with a
   hash at the time it is seen. A backtest only starts once that record is months deep.
6. **Agents propose, code decides.** `.claude/agents/researcher.md` writes proposals; it never
   produces a trade, size or P/L number.

## Hypotheses, ranked

Data checked on 2026-12-06 from this environment (Binance archive via S3) unless marked.

| # | Hypothesis and mechanism | Data and availability | Execution feasibility | Costs | Main bias risks | Validation |
|---|---|---|---|---|---|---|
| H1 | **Funding/basis crowding.** Very positive perp funding means leveraged longs are crowded; forward spot returns are lower and crash risk higher. Spot strategy: reduce exposure when funding is extreme. | Binance USD-M `fundingRate` monthly archive, BTCUSDT from 2020-01 to 2026-10 (HTTP 200 checked); `premiumIndexKlines` 1h. Free, checksummed. | Spot-only (go to cash), no derivatives needed. | Same as today's spot model. | Regime change after 2021 leverage wipe-outs; funding history only for listed perps. | Walk-forward on thresholds, excess vs BTC hold, random-timing null. |
| H2 | **Open interest and long/short positioning.** Fast OI build-ups with price stalls precede liquidation cascades. | `futures/um/daily/metrics` (OI, long/short ratios), from 2020-09. | Spot-only as a risk filter. | Low (filter). | Many correlated variables, easy to overfit; cap grid. | As H1. |
| H3 | **Taker-flow imbalance.** Persistent aggressive buying (taker buy share) carries short-horizon information. | Taker buy volume is already in every kline row (column 10); `aggTrades` for depth. | Hourly bars; our latency is about an hour, so only slow effects can be traded. | Higher turnover; must clear about 30-45 bps per round trip. | Microstructure decays fast; daily data hides it. | Hourly walk-forward with a 1-bar extra delay stress. |
| H4 | **Listing and supply events.** New listings with small float and large unlocks underperform for months after listing (sellers: early holders and unlocks). | Listing dates come free from the archive (first bar), survivorship-free. Unlock schedules: mostly paid; skip or hand-collect. | Long-only: use as an avoid filter for other strategies. | n/a (filter). | Small samples per year; clustered in bull markets. | Event study with matched controls, block bootstrap. |
| H5 | **Prediction-market calibration.** Favorite-longshot and time-to-resolution biases in Kalshi/Polymarket prices. Matt's betting-model experience transfers directly. | Resolved-market price histories via public APIs (Kalshi, Polymarket). Not reachable from this sandbox; reachable from GitHub Actions or Matt's machine. Needs a collector first. | Kalshi is legal for US persons; Polymarket restricts US users. Paper only. | Fees plus bid-ask spread per market; thin books. | Selection of liquid markets after the fact; resolution-rule quirks. | Calibration curves, out-of-time test by month, CLV-style metric against closing prices. |
| H6 | **Solana new-token screening** (PumpGrok's domain). Rug and concentration checks remove most losers; is the remainder positive after costs? | No free survivorship-free history. Build a forward recorder: GeckoTerminal new pools (30 calls/min, free) + public Solana RPC holder snapshots + Jupiter quotes (keyless 0.5 req/s) for executable prices. | Paper only. Real costs are large: slippage, priority fees, MEV. | Likely several percent per round trip on small caps. | The whole field is survivorship-biased; we must record the dead. | Only after 3 to 6 months of recorded launches; fills priced from recorded Jupiter quotes. |
| H7 | **Order-book imbalance** at 1-5% depth bands. | `futures/um/daily/bookDepth`, 2023-01 to now (checked). Top-of-book `bookTicker` only 2023-05 to 2024-04. | Our hourly latency is too slow for most book signals; test as a filter. | n/a | Futures book, spot execution. | As H3. |
| H8 | **Sentiment** (e.g. Crypto Fear & Greed index, contrarian). | Free daily index, history since 2018 (not checked from here). | Spot filter. | Low. | Index methodology changes; look-ahead in revised values. | As H1. |
| H9 | **Cross-exchange price gaps.** | Needs simultaneous quotes from 2+ venues; no free history. Forward collector from Actions only. | Needs funded accounts on both venues plus transfer time; competed by market makers. | Fees on both legs plus withdrawals. | Stale quotes look like arbitrage. | Measure gaps net of fees in the forward record before any strategy. Low priority. |
| H10 | **Wallet behaviour / smart money.** | Labelled wallet data is paid (Nansen, Arkham). Raw RPC is free but heavy. | n/a | n/a | Labels are applied after the fact (look-ahead). | Parked until a free, point-in-time label source exists. |
| H11 | **ETF/equity time-series momentum and low-volatility.** | Stooq/Yahoo daily bars (free, not reachable from the sandbox); Alpaca paper account needs a sign-up. | Alpaca paper trading is free. | Low. | Delisted ETFs missing from free data. | Same engine, separate universe. |

Order of work: H1, H2, H3 (data already in the archive the engine reads), then the forward
recorders for H5 and H6, which need months before they can be tested, so starting them early
matters more than their rank.

## PumpGrok components worth adopting (as ideas; AGPL code is not copied)

| PumpGrok piece | Use here | Status |
|---|---|---|
| Replay recorder with hashed raw responses | Forward recorders for H5, H6, H9 | to build |
| RUG seat checks (mint/freeze authority, holder concentration) | Deterministic features for H6, recorded at first sight | to build |
| Bonding-curve paper fill math | Paper fills for pre-graduation pump.fun tokens in H6 | to build |
| Adversarial "checker" whose default is no | `.claude/agents/verifier.md` | done |
| Ticket/ledger reducer, receipts | Hash-chained ledgers, run records | done |
| SHILL / WHALE / narrative LLM seats | Only as recorded features tested forward; never as decision-makers | parked |

## Next concrete steps (superseded by docs/PHASE2.md, 2026-12-06)

1. Register H1 to H3 in `research/hypotheses.json` with their grids (a pre-registration commit).
2. Extend `data.py` to fetch funding, metrics and hourly klines; add their quality gates.
3. Add excess-over-benchmark DSR (the Monte Carlo bar from `scripts/qa_independent_stats.py`)
   to the verdicts, once Matt approves the gate change (see the PR discussion).
4. Build the forward recorder (H5, H6) as a separate scheduled workflow; it needs its own approval.

# Phase 2: Alternative Alpha Discovery

Status 2026-12-06. Phase 1 (price trend and cross-sectional rules on Binance spot) found no edge
under gates v2.1; those four families are frozen and will not be tuned further. Phase 2 looks for
edges in data other than price, and starts by **recording data that cannot be downloaded later**.

## 1. Architecture

Three record stores, never mixed:

| Store | What it holds | Where | Who writes | Mutability |
|---|---|---|---|---|
| **A. Frozen forward book** | Daily paper decisions and fills for the book frozen 2026-12-06 (4 Phase 1 families, labelled experimental, plus 3 benchmarks) | `paper/`, `ledger/paper.jsonl` on `main` | `paper-step` workflow, 02:30 UTC (+04:30 catch-up) once PR 1 is merged and billing is confirmed | Append-only, hash-chained; never edited, never re-frozen |
| **B. Research ledger** | Every registered trial, every verdict under every gate version, hypothesis registry | `ledger/research.jsonl`, `research/hypotheses.json`, `reports/` on `main` | `python -m sharpstack research` | Append-only; trial count only grows |
| **C. Forward datasets** | Raw responses from public APIs, recorded at the time they were seen | `datasets` branch: `<source>/YYYY/MM/DD/<run>.jsonl.gz`, `state/solana_first_seen.jsonl`, `ledger/collect.jsonl` | `collect` workflow | Append-only; files are never overwritten; gaps are logged, never back-filled |

A Phase 2 strategy that passes the gates goes into a **new experimental book** (`paper/experimental/<hypothesis>/`, own ledger `ledger/experimental.jsonl`), never into book A. Promotion between books needs Matt.

```
public APIs ──collect (read-only, no keys)──> C. datasets branch ──┐
Binance archive (checksummed history) ──────────────────────────────┼──> research (walk-forward, gates v2.1) ──> B. research ledger
                                                                     │                                            │ passes all gates + Matt
frozen book A <── paper-step (daily) <── Binance archive             │                                            v
                                                                     └──────────────────────────────> new experimental paper book
```

Rules carried over: Python standard library only; no keys, wallets, signing or order code (the
safety test enforces it, including a read-only allowlist for Solana RPC methods); every number in
a report comes from a script run on recorded or checksummed data.

## 2. Data integrations

"Retro" = can the history be downloaded later for free. If not, it must be recorded now.

| Data | Source and endpoint | Free limit (checked 2026-12-06) | Retro? | Status |
|---|---|---|---|---|
| Solana new and trending pools | GeckoTerminal `networks/solana/new_pools`, `trending_pools` | Keyless, about 5 calls/min, IP-based | **No** (list is "now" only) | **Built**: `solana_pools`, 2 calls per run |
| Price, liquidity, volume, txns of every token seen | DexScreener `tokens/v1/solana/{up to 30 mints}` | 300 req/min | **No** (no history API) | **Built**: `solana_track`, every run for 48 h after first sight, then daily to day 30 |
| Mint authority, freeze authority, supply, top-20 holders and their owners | Solana public RPC `getAccountInfo`, `getTokenLargestAccounts`, `getMultipleAccounts` | 100 req/10 s per IP | Partly (current state only; the state at launch is gone once it changes) | **Built**: `solana_safety`, at first sight, up to 40 tokens per run |
| Top-50 order books, BTC/ETH/SOL | Binance `data-api.binance.vision`, Coinbase Exchange, Kraken, OKX | Public, generous | **No** for Coinbase/Kraken/OKX; Binance futures `bookDepth` archive exists from 2023 | **Built**: `cex_books`, 12 books + USDT/USD on 2 venues per run |
| Cross-exchange price gaps | Same snapshots, same second | | **No** | **Built** (derived from `cex_books`) |
| Funding rates, second venue | OKX `public/funding-rate` | Public | OKX keeps ~3 months | **Built**: `okx_funding` |
| Funding, open interest, long/short, premium index | Binance futures archive (`fundingRate`, `metrics`, `premiumIndexKlines`) | Free, checksummed | **Yes** (2020 onward) | Next: retrospective fetch for H1/H2, no collector needed |
| Taker-buy volume | Already in every Binance kline row | Free | Yes | Next: H3 |
| Attention: trending searches | CoinGecko `search/trending` (attribution required) | Keyless, about 5 calls/min | **No** | **Built**: `sentiment` |
| Sentiment index | alternative.me Fear & Greed | Public | Yes, but values can be revised; daily full pull detects revisions | **Built**: `sentiment` |
| Labelled wallets ("smart money") | Nansen, Arkham | **Paid** | n/a | Parked (cost; labels applied after the fact = look-ahead) |
| Raw wallet activity | Solana RPC `getSignaturesForAddress` etc. | Free but heavy | Yes, slowly | Parked until E4 shows that holder data carries signal |
| Prediction markets | Kalshi, Polymarket public APIs | Free reads | Partly | Not in this list; H5 stays in the roadmap |

None of these hosts can be reached from the build sandbox (HTTP 403 from its egress proxy), so the
collectors are tested offline against fixture responses; the first live check is the first
`collect` run on GitHub Actions. Response shapes that drift are still stored verbatim, so a
parser change later loses nothing.

**Sampling, stated plainly (revised 2026-12-08).** The Solana record is not a census. A
third-party count puts pump.fun and LaunchLab at about 37,500 launches and 660 graduations a day
(madeonsol.com, August 2026; not independently verified). Each run sees at most 60 new pools (3
pages) plus 20 trending ones, so a run every 2 hours sees roughly 720-960 pools a day, under 3%
of launches. Each run measures its own coverage (`state/coverage.jsonl`: pools seen vs pools
created since the last run, from creation timestamps). What the design does guarantee is narrower:
no token is dropped after first sight, and every adverse outcome is recorded as one (no entry
quote, no exit route = total loss, exit backlog, vanished from DexScreener). Entry into the
sample is by list visibility at run time, which is not random: the trending list is selected on
activity. So the record is **not** called survivorship-free; results generalise only to "tokens
visible on GeckoTerminal's new-pool list at a 2-hour sampling time", and E4 analyses the
new-pool and trending entries separately.

**Cost.** $0. Each run is one GitHub Actions job (billed as at least 1 minute on a private repo).
Every 2 hours = 12 runs/day ≈ 360-720 minutes/month, plus the paper step ≈ 60-150. The free
allowance on a personal account is about 2,000 minutes; with no payment method, usage beyond it
is blocked rather than billed. Storage on the `datasets` branch is estimated at a few MB/day;
bytes per file are in the collect ledger, and the plan moves monthly bundles to release assets if
the branch grows past ~1 GB.

## 3. Implementation priorities

| Order | Item | Why this order |
|---|---|---|
| 1 | Forward recorders (this PR): Solana launches, token safety, order books, cross-venue prices, funding, attention | Data is lost every day they do not run; E4, E5, E6 cannot start without months of record |
| 2 | Retrospective funding / OI / premium fetch from the Binance archive, then E1 and E2 | Data already exists back to 2020; can be tested now |
| 3 | E3 taker flow (hourly bars) | Data already in hand; needs the hourly engine path |
| 4 | E4 Solana screen, first look at 90 days of record, full test at 180 days | Needs the record |
| 5 | E5 cross-venue gaps and E6 book imbalance as measurement studies | Needs 60+ days of synchronous snapshots |
| 6 | E7 attention and sentiment | Weakest prior; cheap to test once recorded |

## 4. Pre-registered experiments

Common to all: walk-forward on data the hypothesis has not seen, gates v2.1 (correlation-aware
Monte Carlo deflated Sharpe over every trial ever registered, excess over the experiment's own
exposure-matched benchmark), 2x-cost stress, holdout evaluated once. The grid in each entry is the
whole grid; adding to it adds trials to the cumulative count. Grids are registered in
`research/hypotheses.json` in a commit before the first run on the data.

### E1 (H1). Funding crowding as a spot risk filter
- **Rationale:** very positive perpetual funding means leveraged longs pay to stay long; they are
  forced sellers in a drawdown. The other side is basis traders who are paid to wait.
- **Data:** Binance USD-M `fundingRate` (8-hourly, 2020-01 onward) for BTC, ETH and the spot
  universe's perps; spot daily bars as now.
- **Signal:** z-score of 7-day mean funding vs its trailing 365-day distribution, computed at the
  daily close from funding prints already published. Hold the asset when z < threshold, else cash.
- **Grid (6):** threshold {1.0, 1.5, 2.0} x universe {BTC only, top-30 equal weight}.
- **Execution:** spot only, next open, current cost model; no derivatives.
- **Benchmark:** BTC hold (BTC universe) or EW universe, exposure-matched.
- **Validation:** walk-forward 2021-2025, holdout 2025-12 onward, random-timing null with the same
  exposure.
- **Failure criteria:** any gate fails, or the filter's excess return comes from fewer than 5
  distinct episodes (one-crash dependence).
- **Addendum, 2026-12-08, written and committed before the first E1 run:**
  - Daily funding = sum of the prints whose `calc_time` falls in that UTC day (keeps 8h/4h/1h
    contracts comparable). The 00:00 print of day D+1 is not visible at the close of D.
  - m7 = mean of the last 7 daily values; z = (m7 - mean H) / sd H, H = m7 over the previous 365
    days, at least 180 values. Before that, z is unknown and the asset is held (no evidence of
    crowding), so the filter equals its benchmark until mid-2020 for BTC. This dilutes, never
    inflates, the excess.
  - Spot symbol -> perpetual: same name, else the 1000x contract. 237 of 255 universe symbols
    have a perp; the other 18 are always held in `funding_ew`.
  - `funding_ew`: weights 1/|universe| for each kept asset, the rest in cash; full rebalance every
    7 days like `bench_ew_universe`, and on other days only when the kept set changes.
  - OOS window, folds, costs, holdout and gates are the same as every other family (gates v2.1).
  - Random-timing null (`scripts/e1_checks.py`): BTC, the filter's on/off mask circularly shifted
    by 1,000 random offsets (seed 20261208) over the OOS window; EW, on each day the same number of
    assets dropped at random. Gross returns, no costs, for both the actual rule and the null.
    Reported as a p-value; it does not override the gates.
  - Episode test: an episode is a run of consecutive days with the filter active. Fail if total
    gross excess over the benchmark is not positive, or if the 4 largest episodes account for
    all of it.

### E2 (H2). Open-interest build-up without price follow-through
- **Rationale:** fast OI growth with flat price = new leveraged positions at similar entry; a
  small move forces liquidations.
- **Data:** `futures/um/daily/metrics` (OI, top-trader and global long/short ratios, 5-min, 2020-09 onward).
- **Signal:** 7-day OI change percentile > p while 7-day |return| < r: go to cash for h days.
- **Grid (6):** p {0.9, 0.95} x h {3, 7, 14}; r fixed at the median absolute 7-day return.
- **Execution, benchmark, validation:** as E1.
- **Failure criteria:** as E1; also fails if the signal fires on fewer than 30 days OOS.
- **Addendum, 2026-12-08, before the first E2 run:** BTC only. The grid has no universe
  dimension, so it is one universe, and BTC has the longest OI series (2020-09 onward; the archive
  is one file per symbol per day, about 2,300 files per symbol). OI(D) = `sum_open_interest` of the
  last 5-minute snapshot stamped on day D. The 7-day OI-change percentile and the median |7-day
  return| use the previous 365 days (at least 180), so r is point-in-time, not a full-sample median.
  Unknown features = hold BTC. A signal on day t means cash for days t..t+h-1 (renewed by a new signal).

### E3 (H3). Taker-flow imbalance
- **Rationale:** persistent aggressive buying carries information that is absorbed slowly.
- **Data:** taker-buy quote volume in each 1h Binance kline (already in the archive).
- **Signal:** 24h taker-buy share z-score; long top-k by z among the liquid universe, rebalanced
  every 24h, with a 1-hour extra delay.
- **Grid (6):** k {5, 10} x lookback {24h, 72h, 168h}.
- **Execution:** hourly fills at the next whole-hour open after the decision (same rule as the
  forward engine), costs as now; must clear about 30-45 bps a round trip.
- **Benchmark:** EW universe, exposure-matched; random-k null.
- **Failure criteria:** any gate; or the edge disappears with one more hour of delay.
- **Addendum, 2026-12-08, before the first E3 run:** decisions are taken at the daily close, so
  24h/72h/168h lookbacks are exactly 1/3/7 daily klines; the taker-buy quote volume comes from the
  same checksummed kline files. z = share over the lookback vs its previous 90 values (at least 60).
  Fills use the daily engine's next-open rule (00:00 UTC), one hour earlier than the registered
  01:00 fill. This deviation can only favour the hypothesis: if E3 fails here it fails; if it
  passes, the 01:00 and 02:00 hourly-delay tests must run before any claim.
- **Addendum 2, 2026-12-08 (Matt: run E3 exactly as registered; do not assume the outcome):**
  `taker_flow_h1` = the same 6-point grid filled at the 01:00 UTC open of the day after the
  decision (open of that hourly kline, Binance spot 1h archive, checksummed). It is registered as 6
  more trials (78 -> 84); the 00:00 variant stays in the ledger and in the count. The pre-registered
  failure criterion "edge disappears with one more hour of delay" is checked by re-running the
  selected configuration with fills at 02:00 (a stress test, not a trial). An order whose fill hour
  has no hourly bar fails and is retried at the next day's fill hour.

### E4 (H6). Solana new-token screen (PumpGrok's domain, tested properly)
- **Rationale:** most new tokens go to zero; deterministic red flags (live mint or freeze
  authority, a top holder that is not the pool, concentrated top-10 supply) should remove a large
  share of rugs. The question is whether what remains is positive after realistic costs.
- **Data:** this PR's record: first sight, safety snapshot at first sight, DexScreener series.
- **Signal:** at first sight, pass = mint authority null AND freeze authority null AND top-10
  non-pool holders < c of supply AND liquidity > L. Entry at the first DexScreener price recorded
  after the safety snapshot; exit at a fixed horizon h.
- **Grid (8):** c {20%, 40%} x L {$10k, $50k} x h {24h, 7d}.
- **Execution:** paper only. Entry and exit priced at the recorded price minus a slippage model
  from recorded liquidity (constant-product impact for a $100 and a $1,000 ticket) plus 1% for fees,
  priority fees and MEV; a token with no recorded price at exit is a -100% loss.
- **Benchmark:** the same tokens unscreened (does the screen help?) and SOL hold (is it worth it?).
- **Validation:** first look at 90 days, decision at 180 days; split by first-seen month;
  bootstrap by token. No holdout reuse.
- **Failure criteria:** screened mean return net of costs not above zero with 95% confidence, or
  not above the unscreened set, or driven by under 1% of tokens.

### E5 (H9). Cross-venue price gaps (measurement study, not a strategy)
- **Rationale:** if gaps net of taker fees on both legs exist, they are someone's edge; usually
  market makers close them first.
- **Data:** `cex_books` snapshots, same run, USDT/USD from Kraken and Coinbase.
- **Measure:** share of snapshots where best bid on one venue exceeds best ask on another by more
  than both taker fees, and the depth available at that price.
- **Failure criteria:** under 1% of snapshots, or under $5k available, means no strategy is built.
  Snapshots are seconds apart across venues; any gap under 10 bps is treated as timing noise.

### E6 (H7). Order-book imbalance as a slow filter
- **Data:** `cex_books` (forward) plus Binance futures `bookDepth` archive (2023 onward, retro).
- **Signal:** bid minus ask depth within 1% of mid, normalised; hold BTC when above its 30-day
  median. **Grid (4):** band {1%, 2%} x smoothing {1 day, 3 days}.
- **Benchmark:** BTC hold, exposure-matched. **Failure:** any gate; our latency is hours, so a
  pass would itself be suspicious and must be re-checked against the 1-hour delay stress.

### E7 (H8). Attention and sentiment
- **Data:** CoinGecko trending (forward), Fear & Greed (retro from 2018, revisions logged).
- **Signal:** contrarian: go to cash when Fear & Greed > 80 for 3 days; for trending, the
  return of coins over the 7 days after they enter the trending list vs matched non-trending
  coins of similar size.
- **Grid (4):** F&G threshold {75, 80} x hold {7, 14 days}; trending is a measurement study.
- **Failure criteria:** any gate; F&G result that depends on a revised index value.
- **Addendum (H8), 2026-12-08, before any test:** strategy `fg_btc`: hold BTC; go to cash for
  `hold` days once the Fear & Greed value has been above `threshold` on 3 consecutive days. Only
  index values timestamped on or before the decision day are used. Fill at the next 00:00 UTC open
  (engine rule). Grid (4): threshold {75, 80} x hold {7, 14}. Benchmark: BTC hold, exposure-matched;
  random-timing null as E1. Rejection: any gate v2.1, or fewer than 5 distinct episodes. **Data
  status:** alternative.me is not reachable from the build sandbox, so H8 is registered but not run;
  it runs on the first approved research-loop run, which fetches the full history once and logs
  any later revision. Trials are counted when first run.

### H4. Listing supply as an avoid filter
- **Rationale:** recently listed tokens carry unlocks and early-holder supply; buyers of the
  equal-weight universe may be better off without them.
- **Data:** Binance spot daily archive; listing age = days since the pair's first archive bar
  (point-in-time). Pairs listed before the archive starts (2017-08) count as old.
- **Signal:** `listing_ew` = `bench_ew_universe` (top-30 by ADV, at least 90 days of history,
  weekly rebalance) minus pairs younger than `exclude_days`; their weight stays in cash.
- **Fill timing:** next 00:00 UTC open, current cost model.
- **Grid (2):** exclude_days {180, 365}. (Under 90 is impossible: the universe already requires
  90 days of history.) Trials 84 -> 86.
- **Benchmark:** EW universe, exposure-matched; random-drop null (drop the same number of pairs
  at random each rebalance), reported.
- **Rejection:** any gate v2.1; or the excluded set is under 20 distinct pairs over the OOS window.

## 5. What is not done yet, and why
- No Phase 2 experiment has been run. E1-E3 need a retrospective fetch (next); E4-E7 need recorded data.
- The collectors have never touched the live APIs (the sandbox cannot reach them). The first
  manual run on Actions is the real test; failures are recorded per call, not fatal.
- The cadence (and whether to host collection in a public data repo instead) is Matt's decision;
  the workflow ships manual-only.

### H12. Cross-sectional funding positioning (crowded shorts) — research-task demonstration
- **Registered 2026-12-08, before any run, by the research task (prompts/research-task.md).**
- **Rationale:** perpetuals whose funding is most negative have crowded leveraged shorts paying
  longs to stay short; forced covering should pay a premium to spot holders. Distinct from E1, which
  filtered each asset on its own funding history; here assets are ranked against each other.
- **Data:** Binance USD-M fundingRate archive already fetched for E1 (237 perps, checksummed).
- **Signal:** at the close of day t, m_L = mean of daily funding over days t-L+1..t (prints strictly
  before the close; all L days required). Hold the k universe members with the LOWEST m_L, 1/k each;
  rebalance every 7 days. Universe members without a perp or without L days are not eligible.
- **Fill timing:** next 00:00 UTC open, current cost model.
- **Grid (4):** k {5, 10} x L {7, 30} days. Cumulative trials 86 -> 90.
- **Benchmark:** EW universe, exposure-matched; random-k selection null (same k, same rebalance).
- **Rejection:** any gate v2.1 (including random-k percentile < 0.95, 2x cost stress, holdout).


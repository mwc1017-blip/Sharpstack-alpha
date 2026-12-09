# Research queue

Generated 2026-12-09T12:56:15+00:00 by `python -m sharpstack loop` (no Claude session).

| # | Kind | Hypothesis | Task |
|---|---|---|---|
| 1 | propose | - | No hypothesis is testable now. NEEDS_CLAUDE: researcher agent proposes new pre-registered hypotheses (docs/DISCOVERY_ROADMAP.md rules). |
| 2 | build_needed | H11-etf-momentum-lowvol | NEEDS_CLAUDE: no equity data source reachable from the sandbox yet |
| 3 | build_needed | H7-orderbook-imbalance | NEEDS_CLAUDE: bookDepth archive only from 2023; short OOS |
| 4 | build_needed | H8-sentiment | NEEDS_CLAUDE: Fear & Greed history not reachable from the sandbox |
| 5 | recording | H9-cross-exchange | 0 of 60 days recorded (60 to first look) |
| 6 | recording | H10-wallet-behaviour | 0 of 90 days recorded (90 to first look) |
| 7 | recording | H6-solana-new-token-screen | 0 of 90 days recorded (90 to first look) |

# Opportunity screen

Venue facts checked 2026-12-08. Ranks readiness for the next gate, not expected profit.

## Build needed

Data free and retrievable, but code or a grid is missing

| Hypothesis | Market | Signal data | Paper execution | Round trip (bps) | Data cost | Detail |
|---|---|---|---|---|---|---|
| H11-etf-momentum-lowvol | us_equities_etf | stooq | alpaca_paper | 40 | $0 | no equity data source reachable from the sandbox yet |
| H7-orderbook-imbalance | crypto_spot_major | binance_archive, coinbase_exchange_public, kraken_public, okx_public | binance_archive | 30 | $0 | bookDepth archive only from 2023; short OOS |
| H8-sentiment | crypto_spot_major | binance_archive | binance_archive | 30 | $0 | Fear & Greed history not reachable from the sandbox |

## Recording

Needs forward data that cannot be downloaded later; collector built

| Hypothesis | Market | Signal data | Paper execution | Round trip (bps) | Data cost | Detail |
|---|---|---|---|---|---|---|
| H9-cross-exchange | cross_venue | coinbase_exchange_public, kraken_public, okx_public | none | unknown | $0 | 0 of 60 days recorded (60 to first look) |
| H10-wallet-behaviour | solana_wallets | solana_public_rpc | jupiter | per-trade quote | $0 | 0 of 90 days recorded (90 to first look) |
| H6-solana-new-token-screen | solana_new_tokens | geckoterminal, solana_public_rpc, dexscreener | jupiter | per-trade quote | $0 | 0 of 90 days recorded (90 to first look) |

## Not started

No collector and no grid

| Hypothesis | Market | Signal data | Paper execution | Round trip (bps) | Data cost | Detail |
|---|---|---|---|---|---|---|
| H5-prediction-market-calibration | prediction_markets | - | none | unknown | $0 | no collector, no grid |

## Rejected

Failed its gates; kept for the record

| Hypothesis | Market | Signal data | Paper execution | Round trip (bps) | Data cost | Detail |
|---|---|---|---|---|---|---|
| H0-price-trend-and-xs | - | - | none | unknown | $0 | 0 of 4 passed (research run 89721be11f67eacb). No excess return over BTC buy-and-hold. |
| H1-funding-crowding | crypto_spot_major | binance_archive | binance_archive, alpaca_paper | 30 | $0 | Rejected 2026-12-08, run 53f81c36148fe8f4 (78 cumulative trials; first run 2bb4ff664937a293 at 66). Best funding_btc(z=2.0): OOS Sharpe 0.85 vs BTC hold 1.01, matched excess Sharpe -0.48; funding_ew(z=2.0): OOS 0.44 vs EW 0.55. Random-timing p 0.54-0.70 (BTC), random-drop p 0.79-0.98 (EW); total gross excess negative at every threshold (reports/e1_checks.json). Crowded funding preceded further gains as often as falls. |
| H12-xs-funding-positioning | crypto_perp_signals | binance_archive | binance_archive | 30 | $0 | Rejected 2026-12-08 by the research task, run e40f45f6f452ac48 (90 cumulative trials). Best funding_xs(k=10,lookback_d=7): OOS Sharpe 0.55 vs EW 0.55, CAGR 8.2%, max DD 93.8%, 1,048 round trips; matched excess Sharpe 0.20 vs bar 0.879, excess DSR 0.048; beats random-k selection (percentile 1.0) but not equal weight; holdout -1.57 / -69.8%; 2x cost Sharpe 0.41. |
| H2-oi-positioning | crypto_spot_major | binance_archive | binance_archive, alpaca_paper | 30 | $0 | Rejected 2026-12-08, run 53f81c36148fe8f4. Best oi_btc(hold=14,p=0.95): OOS Sharpe 1.09 vs BTC 1.01, matched excess Sharpe 0.60 vs bar 0.83, excess DSR 0.30, 16 round trips (too few), holdout Sharpe -0.81 (-36.3% vs BTC -49.6%). |
| H3-taker-flow | crypto_spot_major | binance_archive | binance_archive | 30 | $0 | Rejected 2026-12-08, run 53f81c36148fe8f4. Best taker_flow(k=10,lookback_d=7): OOS Sharpe 0.24, CAGR -18.6%, max DD 98.4%, 4,209 round trips; matched excess Sharpe -0.86; fails 2x cost stress. Next-open fills were one hour more favourable than registered, so the hourly-delay test was not needed. Re-run as registered (01:00 UTC fill, taker_flow_h1, run 14d0315b2439c833, 86 trials): OOS Sharpe 0.22, CAGR -20.2%, matched excess Sharpe -0.94, excess DSR 0.000, holdout -1.45 / -69.0%; 02:00 delay stress Sharpe 0.22. Rejected under both fill rules. |
| H4-listing-supply | crypto_spot_alt | binance_archive | binance_archive | 30 | $0 | Rejected 2026-12-08, run 14d0315b2439c833. Best listing_ew(exclude_days=365): OOS Sharpe 0.56 vs EW 0.55, matched excess Sharpe 0.22 vs bar 0.85, excess DSR 0.064, holdout -1.04 / -47.9% (EW -59.8%). Random-drop p 0.01 on gross Sharpe (reported, not a gate) but total gross excess -0.53; 112 distinct pairs excluded. |

## Coverage by market

| Market | Open hypotheses |
|---|---|
| crypto_spot_major (BTC, ETH and top-30 spot pairs) | H7-orderbook-imbalance, H8-sentiment |
| crypto_perp_signals (Perpetual funding, open interest, basis used as signals for spot positions (no derivatives traded)) | none yet |
| crypto_spot_alt (Smaller listed spot pairs) | none yet |
| cross_venue (Same asset on several venues at the same moment) | H9-cross-exchange |
| solana_new_tokens (Tokens first seen in new or trending pool lists) | H6-solana-new-token-screen |
| solana_liquid_tokens (Established Solana tokens routable on Jupiter) | none yet |
| solana_wallets (Creator and top-holder wallet behaviour) | H10-wallet-behaviour |
| us_equities_etf (US-listed ETFs and equities) | H11-etf-momentum-lowvol |
| prediction_markets (Kalshi, Polymarket) | H5-prediction-market-calibration |

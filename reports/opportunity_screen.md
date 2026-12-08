# Opportunity screen

Venue facts checked 2026-12-08. Ranks readiness for the next gate, not expected profit.

## Testable now

Data free and in hand, grid pre-registered: can run through gates v2.1 now

| Hypothesis | Market | Signal data | Paper execution | Round trip (bps) | Data cost | Detail |
|---|---|---|---|---|---|---|
| H1-funding-crowding | crypto_spot_major | binance_archive | binance_archive, alpaca_paper | 30 | $0 | 6 trials pre-registered |
| H2-oi-positioning | crypto_spot_major | binance_archive | binance_archive, alpaca_paper | 30 | $0 | 6 trials pre-registered |

## Build needed

Data free and retrievable, but code or a grid is missing

| Hypothesis | Market | Signal data | Paper execution | Round trip (bps) | Data cost | Detail |
|---|---|---|---|---|---|---|
| H11-etf-momentum-lowvol | us_equities_etf | stooq | alpaca_paper | 40 | $0 | no equity data source reachable from the sandbox yet |
| H3-taker-flow | crypto_spot_major | binance_archive | binance_archive | 30 | $0 | needs the hourly engine path |
| H4-listing-supply | crypto_spot_alt | binance_archive | binance_archive | 30 | $0 | no pre-registered grid yet |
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

## Coverage by market

| Market | Open hypotheses |
|---|---|
| crypto_spot_major (BTC, ETH and top-30 spot pairs) | H1-funding-crowding, H2-oi-positioning, H3-taker-flow, H7-orderbook-imbalance, H8-sentiment |
| crypto_perp_signals (Perpetual funding, open interest, basis used as signals for spot positions (no derivatives traded)) | none yet |
| crypto_spot_alt (Smaller listed spot pairs) | H4-listing-supply |
| cross_venue (Same asset on several venues at the same moment) | H9-cross-exchange |
| solana_new_tokens (Tokens first seen in new or trending pool lists) | H6-solana-new-token-screen |
| solana_liquid_tokens (Established Solana tokens routable on Jupiter) | none yet |
| solana_wallets (Creator and top-holder wallet behaviour) | H10-wallet-behaviour |
| us_equities_etf (US-listed ETFs and equities) | H11-etf-momentum-lowvol |
| prediction_markets (Kalshi, Polymarket) | H5-prediction-market-calibration |

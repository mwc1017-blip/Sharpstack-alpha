# Data sources, integrations and frameworks (December 2026)

Selection criteria, in order: can the data be checked independently; is the full historical
population available (survivorship); can simulated fills be made realistic; cost; can it be
fetched from where the system runs.

## Where the system can run, and what it can reach

| Runner | Market APIs reachable | Notes |
|---|---|---|
| This cloud build sandbox | Only Binance's public archive (via its S3 endpoint), GitHub, PyPI | Exchange APIs, DexScreener, Jupiter, Yahoo, Stooq, Polymarket, Kalshi, CoinGecko, GeckoTerminal all refused by the sandbox egress policy (HTTP 403). |
| Matt's computer | All public endpoints | Set `SHARPSTACK_BINANCE_BASE=https://data.binance.vision` (US users: the archive is downloadable, but binance.com trading is not available in the US; we never trade). |
| GitHub Actions (free minutes on a private repo) | All public endpoints | Workflow ships as manual-only. A daily schedule needs Matt's approval. |

## Data sources evaluated

| Source | What | History | Survivorship | Cost | Verdict |
|---|---|---|---|---|---|
| **Binance public archive** (data.binance.vision) | Spot + futures klines, aggTrades, futures bookTicker, funding | 2017-08 onward | Keeps delisted pairs | Free, no key | **Chosen.** SHA-256 per file. |
| Coinbase / Kraken public REST | OHLCV | Years, paged | Current products only | Free | Second venue for cross-exchange checks; blocked in the sandbox. |
| DexScreener API | Current DEX pairs, 24h stats | **None** | Live tokens only | Free, 300 req/min pair endpoints | Monitoring only; cannot backtest. |
| GeckoTerminal API | DEX pool OHLCV | Limited | Live pools | Free, 30 req/min | Possible for a forward-only Solana study. |
| Jupiter API | Quotes, prices, swaps | None | n/a | Keyless 0.5 req/s; free key 1 req/s | Forward quote sampling only (real executable prices). Never swap. |
| Alpaca | US equities/ETF + crypto data, paper-trading account | Years | Delisted coverage not verified | Free paper account, needs sign-up | Good later path for ETF strategies with a real paper broker; account sign-up needs Matt. |
| Stooq / Yahoo | Daily equity/ETF bars | Decades | Mostly current tickers | Free, unofficial | Acceptable for ETF trend tests (ETFs rarely delist); blocked in the sandbox. |
| Polymarket gamma/CLOB, Kalshi | Prediction-market prices | Partial | Resolved markets available | Free reads | Phase 2 candidate; blocked in the sandbox. |

Facts on DexScreener, GeckoTerminal and Jupiter limits are from:
[CoinPaprika's free DEX API comparison](https://coinpaprika.com/education/best-free-dex-api-2025-dexpaprika-vs-dextools-vs-geckoterminal-vs-dexscreener-vs-birdeye)
and [Jupiter rate limits](https://developers.jup.ag/docs/portal/rate-limits). Alpaca plan limits
were not verified in this pass ([Alpaca market data docs](https://docs.alpaca.markets/docs/market-data/getting-started/)).

## Open-source frameworks considered

| Framework | Fit | Why not now |
|---|---|---|
| vectorbt | Fast vectorised research | Needs numpy/pandas/numba; vectorised fills hide order-level failures. |
| backtrader | Event-driven, mature | Unmaintained; heavy for 1 market. |
| NautilusTrader | Production-grade event engine | Large Rust/Python stack; overkill for a daily-bar MVP. |
| freqtrade | Crypto bots with dry-run | Built around live exchange connections and keys. |
| Lean (QuantConnect) | Full platform | C#/Docker; data licensing. |
| zipline-reloaded | Equities | Bundles and calendars; not 24/7 crypto. |

Decision: standard-library Python, about 1,850 lines, so every number can be traced to a line of
code and the whole system runs with zero dependencies. Any of the above can replace the engine
later if a strategy survives and needs intraday data.

## Initial market: why Binance spot, daily bars

| Criterion | Binance spot daily | Solana memecoins | Cross-exchange arb | US ETFs | Prediction markets |
|---|---|---|---|---|---|
| Free complete history | Yes, checksummed | No | Needs synchronous quotes (no free history) | Yes | Partial |
| Survivorship-free | Yes (delisted kept) | No | n/a | Mostly | Yes |
| Realistic costs from data | Fee known; spread estimated | Curve math only | Needs order books | Yes | Needs books |
| Reachable from this sandbox | Yes | No | No | No | No |
| Credible in one session | Yes | No | No | Yes (on Matt's machine) | Later |

Cross-exchange arbitrage on liquid pairs is competed down to fees and needs funded accounts on
both venues and transfer latency modelling; on daily data it cannot even be measured. It is not
a starting market.

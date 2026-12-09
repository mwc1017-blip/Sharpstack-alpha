# Multi-venue architecture

Status 2026-12-08. Matt's direction (2026-12-08): build a platform-independent execution and
market-data layer; the venue a broker happens to support must not choose the research. The
internal simulator stays the validation and accounting layer for every market.

## 1. Layers

| Layer | Code | What it does | Status |
|---|---|---|---|
| Signals | `sharpstack/strategies.py`, Phase 2 experiments | Decide target weights from data; never see a venue | implemented |
| Pricing | `sharpstack/venues/pricing.py` | Turn an order into a priced fill: `BookPricer` walks a recorded order book; `JupiterPricer` asks Jupiter for an executable route quote | implemented, tested offline |
| Broker | `sharpstack/capital/broker.py` (`SimBroker`), `venues/quotesim.py` (`QuoteSimBroker`), `capital/alpaca.py` (`AlpacaPaperBroker`) | Same interface: submit, sync fills, positions, cash | implemented, tested offline |
| Capital | `sharpstack/capital/account.py` | Hash-approved limits, kill switch, reconciliation, FIFO lots, tax export; one ledger per account | implemented, tested |
| Registry | `config/venues.json` | Venues, markets, costs (with source or "unverified"), and which hypothesis maps to which market | implemented |
| Screen | `sharpstack/screen.py` -> `reports/opportunity_screen.md` | Ranks every hypothesis by readiness for its next gate | implemented, tested |

A live venue later would be one more `Broker` implementation behind the same capital layer; the
capital account, limits, reconciliation and reports do not change. No live implementation exists
and `make_broker("live")` raises.

## 2. Can actionable Solana data be collected at $0?

| Question | Answer | How | Limits |
|---|---|---|---|
| Actionable quotes | **Yes** | Jupiter `swap/v2/order` without a taker returns a routed quote (in/out amounts, price impact, fee) and no transaction | Keyless 0.5 RPS. A quote is not a fill: no MEV, landing failure or priority-fee spike, so a 50 bps haircut and $0.05 per trade are added (estimates) |
| Liquidity | **Yes** | GeckoTerminal pool reserves at first sight, DexScreener liquidity series | No history API: must be recorded |
| Wallet activity | **Yes, raw, slowly** | Public RPC `getSignaturesForAddress` / `getTransaction` for the creator and top-5 holders, at first sight and 24 h | 100 req/10 s per IP, "not for production". Labelled "smart money" is paid (Nansen, Arkham) and parked |
| New tokens | **Yes, a sample** | GeckoTerminal new and trending lists every run; Jupiter `tokens/v2/recent` daily | Not a census: under 3% of launches at a 2-hour interval (see PHASE2.md). No exclusion after first sight; entry into the sample is by list visibility, so not survivorship-free |

All of it is built as collectors (`jupiter_shadow`, `solana_wallets`, `venue_coverage`,
plus the Phase 2 set). None has been run live: the build sandbox gets HTTP 403 from these hosts,
so every collector is tested against fixture responses. The first live check is the first
`collect` workflow run, which waits on Matt's cadence and hosting decision.

## 3. Venue evaluations

| Venue | Use in SharpStack | Why | Not used for |
|---|---|---|---|
| Binance archive | History for all crypto research | Free, checksummed, survivorship-free, back to 2017-2020 | Trading (US access) |
| Alpaca paper | Lifecycle rehearsal for US equities/ETFs and major crypto | Real broker API with a paper host; the same code could point at a funded account later after approval | Choosing the research universe; Solana (SOL unconfirmed); slippage realism (paper fills at NBBO) |
| Jupiter | Executable Solana prices for every simulated fill | Real route quotes at $0, no key | Order placement (no signing code exists; safety test blocks it) |
| DexScreener, GeckoTerminal | Solana discovery and liquidity record | Free, keyless | Execution prices |
| Coinbase, Kraken, OKX public | Order books, cross-venue gaps, coverage | Keyless | Paper trading: Coinbase's sandbox is static mock data, so it cannot rehearse fills |

## 4. Accounts Matt needs now

None are required. The Alpaca paper account stays optional (see `docs/BROKER_PAPER.md`). No
Solana wallet, Coinbase key or Jupiter key is needed for anything built so far.

## 5. Costs

$0. Collectors run on GitHub Actions minutes inside the free allowance once enabled (estimate in
`docs/PHASE2.md` section 2). The heavier Solana collectors add about 1-3 minutes per run at the
keyless rate limits (estimate: about 15 Jupiter entry quotes and 20 exit quotes at 2.1 s each,
plus up to 10 tokens x 7 RPC calls); measured runtime will be in the collect ledger.

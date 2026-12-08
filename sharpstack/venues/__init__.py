"""Venue-independent market data and simulated execution. See docs/MULTI_VENUE.md.

Every venue is described in config/venues.json. Execution always goes through the `Broker`
interface (sharpstack/capital/broker.py) and SharpStack's own CapitalAccount, so the internal
FIFO book, limits, kill switch and reconciliation are the same for every market:

  SimBroker           daily-bar fills (research replays)
  QuoteSimBroker      fills priced from an executable quote at submit time:
                        - JupiterPricer: Jupiter quote (route, price impact, fee) for Solana tokens
                        - BookPricer:    walk a venue's order book (Coinbase, Kraken, OKX, Binance)
  AlpacaPaperBroker   Alpaca's own paper API (equities and supported crypto)

None of these can move money; live adapters are stage 4 (docs/PROMOTION_CRITERIA.md).
"""

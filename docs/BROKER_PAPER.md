# Broker-paper: Alpaca PAPER account integration

Status 2026-12-08: built and tested offline against a fake Alpaca (`tests/test_broker_paper.py`).
**Never run against Alpaca**: the build sandbox cannot reach it, and no paper account or key exists yet.
Paper only. No live trading, no bank link, no money, $0.

## 1. Does Alpaca fit our strategies?

| Strategy / hypothesis | Needs | Alpaca | Fit |
|---|---|---|---|
| tsmom_btc (BTC timing) | BTC spot, daily | BTC/USD, 24/7, fractional, market/limit/stop-limit, `gtc`/`ioc` [1] | **Yes**: used for the operational rehearsal |
| breakout, xs_mom, xs_rev (altcoin cross-section) | Top-30 liquid alts by volume | About 20 coins / 56 pairs (AAVE, AVAX, BAT, BCH, BTC, CRV, DOGE, DOT, ETH, GRT, LINK, LTC, MKR, SHIB, SUSHI, UNI, XTZ, YFI + stablecoins per a June 2024 list [2]; SOL availability not confirmed) | **Partial**: much smaller universe, so it would be a different strategy and need its own research |
| E1-E3 (funding, OI, taker flow as BTC/ETH filters) | BTC/ETH spot | Yes | **Yes** if they qualify |
| E4 Solana new tokens | DEX tokens | No | **No**: on-chain only |
| E5 cross-venue | Several venues | Single venue | **No** |
| H11 ETF trend / low-vol | US ETFs | Core Alpaca product, commission-free | **Yes**: the best natural fit, not yet researched |
| Shorting / margin | n/a | Crypto can't be shorted or margined [1] | Matches our long-only policy |

How paper fills differ from reality [3]:
* Fills happen at the real-time NBBO when marketable, with random partial fills 10% of the time.
* Market impact, latency slippage, queue position and regulatory fees are **not** modeled.
* Paper-only accounts get IEX equity data only.

So Alpaca paper tests the operational lifecycle and API behavior; it says little about execution
cost for size. Crypto fees on live start at 15/25 bps maker/taker [4]; whether paper charges them is
not documented. The adapter books CFEE fee activities if they appear.

**Verdict:** appropriate for the full operational rehearsal now (BTC/USD), and as the first live
venue for BTC/ETH or ETF strategies. Not appropriate for altcoin breadth or Solana.

Sources: [1] [Alpaca crypto spot trading](https://docs.alpaca.markets/us/docs/crypto-trading),
[2] [supported coins](https://alpaca.markets/support/what-are-the-supported-coins-pairs),
[3] [paper trading](https://docs.alpaca.markets/docs/paper-trading),
[4] [crypto fees](https://docs.alpaca.markets/docs/crypto-fees).

## 2. Architecture

```
Binance archive (checksummed) ── signal at daily close ─┬─> internal paper book (paper.py, Binance hourly fills)  [unchanged, independent]
                                                         └─> operate.step ─> CapitalAccount ─> Broker interface
Alpaca market data (quotes) ── monitoring, marks ───────────────┘   limits, checks,       ├─ SimBroker (replays, tests)
                                                                   kill switch, FIFO,    ├─ AlpacaPaperBroker (this)
                                                                   reconciliation        └─ live adapter: stage 4 only, separate reviewed change
```

The live transition swaps one class that implements `Broker` (cash, positions, submit, fills,
open_orders), plus a new approved limits file. Sizing, risk checks, kill switch, reconciliation,
accounting, ledger, reports and workflow are the same code. The account state is rebuilt from
its ledger on every run (event sourcing), so the machine running it can change without migration.

| Lifecycle step (Matt's list) | Where |
|---|---|
| Autonomous market monitoring | `operate.step` → Alpaca quotes each run; `CapitalAccount.monitor` marks and checks limits |
| Signal generation | `operate.signal_targets`: frozen strategy on the same checksummed data as research, once per new daily close |
| Pre-trade risk checks | `CapitalAccount.step`: allowed symbols, long-only, position/gross/order caps, turnover, orders/day, no-churn threshold |
| Simulated order submission via brokerage API | `AlpacaPaperBroker.submit`: market orders, deterministic `client_order_id` (a retry can't double-submit) |
| Order and fill reconciliation | Broker fill activities synced into SharpStack's own FIFO book; positions and cash compared every run; deferred while orders are open; a break halts |
| Position monitoring | Every run: marks, unrealized P/L, drawdown, daily loss |
| Automated simulated exits | Strategy exit signal; 15% protective stop per position (re-entry blocked until the signal resets); flatten on drawdown or daily-loss halt |
| Capital allocation and accounting | Capital at risk = min(equity, cap) × strategy share; FIFO realized/unrealized, fees, tax lots, transactions |
| Emergency shutdown | HALT file, automatic halts, human-approved resume (`docs/CAPITAL_POLICY.md` §6) |
| Daily performance reporting | `reports/broker_paper/YYYY-MM-DD.md` + `latest.json`, including the internal-book comparison |

The paper adapter can't be pointed at live (all tested): the host is a hard-coded constant, the
key must start with PK and the account number with PA, and endpoints are allowlisted (no wallets,
transfers, bank or account configuration). The safety test fails on the live host anywhere in
code, and on any workflow secret other than the two paper key names.

## 3. What Matt needs to set up (in order)

Nothing here costs money. Don't fund anything, link a bank, or create live keys.

1. **Merge PRs 1 and 3, then this PR** (and PR 2 for the collectors). Confirm the GitHub
   billing setting (no payment method, or a $0 Actions budget), so minutes can't be charged.
2. **Alpaca paper account.** Sign up at alpaca.markets with email only. A paper-only account needs
   no funding or bank link. In the paper dashboard choose *Open New Paper Account* with a
   **$1,000** starting balance, which matches the proposed limits. Check that crypto is enabled for
   your state.
3. **Paper API key.** In that paper account, generate an API key. The id starts with **PK**. Never
   paste it into chat, a file, an issue or a commit. Claude must never see it.
4. **Store it in a GitHub Environment** (recommended for autonomous runs):
   * Repo → Settings → Environments → New environment `alpaca-paper`.
   * Set Deployment branches to `main` only.
   * Add environment secrets `APCA_PAPER_KEY_ID` and `APCA_PAPER_SECRET_KEY`.

   Risk accepted: anyone who can merge to `main` could read a paper key. A paper key can't move
   money and Alpaca rejects it on the live host, so the worst case is a corrupted paper experiment.
   Live keys must never go here (stage 4 uses a separate executor on a machine you control).

   *Alternative, your Mac only:* `security add-generic-password -s sharpstack-alpaca-paper -a key_id -w`
   and again with `-a key` (each prompts for the value). The adapter reads the keychain first.
5. **Approve two files** (add them via GitHub's web editor in a PR, then merge):
   * `approvals/capital/alpaca-paper-limits.json`:
     `{"environment": "paper", "limits_sha256": "<sha256 of config/capital/alpaca_paper_limits.json>", "approved_by": "Matt", "approved_at": "<UTC time>", "note": "broker-paper rehearsal"}`
     (the hash is in the PR description; any edit to the limits needs a new approval).
   * `approvals/capital/alpaca-paper-initial-deposit.json`:
     `{"type": "deposit", "amount": 1000.0, "approved_by": "Matt", "approved_at": "<UTC time>", "note": "paper starting balance"}`
6. **Initialise once:** Actions → broker-paper → Run workflow, with
   `init_approval = approvals/capital/alpaca-paper-initial-deposit.json`. The run refuses unless the
   paper account shows exactly $1,000 cash and no positions.
7. **Run one manual step** (Run workflow with the input empty) and read
   `reports/broker_paper/<date>.md`.
8. **Approve a schedule** in the project thread. The proposal is every 4 hours, which is about
   300-540 Actions minutes a month.

## 4. Known limits
* Alpaca response shapes are taken from public docs and coded defensively, but they are unverified
  until the first real run. A shape mismatch fails closed (an error or a reconciliation halt),
  never into a trade.
* The rehearsal strategy failed the research gates. Its P/L is not evidence of anything.
* The internal-book comparison shows "no forward decisions yet" until the daily paper step runs
  (PR 1 merge + billing).

# Capital Management and Brokerage Integration

Status 2026-12-08: **simulation only.** No accounts are open and no credentials have been
requested. No money has been deposited and no live code exists. This document is the
roadmap; `sharpstack/capital/` is the simulated layer, which is built and tested.

Objective (Matt): bounded financial autonomy. Matt manually funds a dedicated account. SharpStack
operates inside limits he has explicitly approved. Live deployment must be earned through
independently validated performance.

## 1. Broker and wallet evaluation (public documentation, checked 2026-12-07/08)

| | Alpaca Trading API | Coinbase Advanced Trade API | Dedicated Solana wallet |
|---|---|---|---|
| Assets | US equities/ETFs (commission-free) and crypto spot | Crypto spot (perps in some regions) | SPL tokens via DEX aggregators |
| Separate paper environment | **Yes, a real one.** Separate host (`paper-api.alpaca.markets` vs `api.alpaca.markets`) and separate credentials. A paper key on the live host is rejected (HTTP 401) [1] | **No real one.** The sandbox returns "static and pre-defined" mocked responses, without auth [2]. Paper trading must be our own simulator | **No.** Devnet has no real liquidity; paper = our simulator priced from recorded quotes |
| Can automation be denied withdrawals? | Partly. Trading keys "cannot initiate ACH bank deposits or request wire withdrawals"; bank funding is dashboard + MFA [1]. **But** crypto address whitelisting is inside the key's scope [1], and crypto withdrawals exist via the Crypto Wallets API, which Alpaca must enable on request, with a whitelist approved within about 24 h [3]. Keep that API off. | **Yes.** CDP keys have separate `view`, `trade` and `transfer` scopes [4]. Issue `view` + `trade` only. Keys are scoped to one portfolio [5] | **No.** Whoever holds the key can move everything the wallet holds. The only bound is the balance. A Squads multisig treasury can drip-fund the hot wallet under a per-period spending limit to listed destinations [6] |
| Key restriction | Key scopes and IP allowlists not documented [1] | IP allowlist for keys (IPv4/IPv6); Ed25519 recommended [7] | n/a: signing key itself |
| Fees, lowest tier | Crypto 0.15% maker / 0.25% taker [8]; equities $0 commission | Not verified in this pass (the fee page did not load) | DEX fee + slippage + priority fee/MEV, often several % on small caps |
| Fit for SharpStack | **Best first live venue**, if a strategy on equities/ETFs or liquid crypto qualifies | Good for crypto if Alpaca's crypto list or state availability doesn't fit; strongest permission model | **Last.** Highest operational risk; only for a qualified E4 strategy, with a small balance cap |

Sources: [1] [Alpaca: scope of Trading API credentials](https://alpaca.markets/learn/api-key-security-best-practices-for-alpaca-builders),
[2] [Coinbase Advanced Trade sandbox](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/sandbox),
[3] [Alpaca Crypto Wallets API](https://docs.alpaca.markets/us/docs/crypto-wallets-api),
[4] [Coinbase Advanced Trade scopes](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/rest-scopes),
[5] [Coinbase portfolios](https://docs.cdp.coinbase.com/coinbase-business/advanced-trade-apis/guides/portfolios),
[6] [Squads spending limits](https://docs.squads.so/main/navigating-your-squad/settings/spending-limits),
[7] [CDP security best practices](https://docs.cdp.coinbase.com/get-started/authentication/security-best-practices),
[8] [Alpaca crypto fees](https://docs.alpaca.markets/docs/crypto-fees).
Not verified here: Alpaca crypto availability in Matt's state, Coinbase fee tiers, and whether a
Coinbase portfolio-scoped key can move funds between portfolios (the docs do not say). Each
gets checked before any account is opened.

**Recommendation.** Paper on our own simulator now (built). When a strategy qualifies, shadow it
on the **Alpaca paper** account, which is free and reaches the real API surface with no money at
risk. The first live venue is Alpaca for equities/ETF or liquid-crypto strategies, or Coinbase
(view + trade key, IP-allowlisted, one portfolio) for crypto. A Solana wallet only for a
qualified E4 strategy, with a hard balance cap and a multisig treasury.

## 2. Architecture

```
                       ┌──────────────── Matt only ────────────────┐
                       │ funds/withdraws at the broker (web + MFA)  │
                       │ merges approvals/capital/*.json            │
                       │ creates keys, stores them in the vault     │
                       └───────────────┬────────────────────────────┘
                                       │ approved limits (sha256)
 research ─> qualified strategy ─> targets ─> CapitalAccount (deterministic) ─> Broker interface
   (gates v2.1)                                 sizing, pre-trade checks,       ├─ SimBroker   (built)
                                                kill switch, reconciliation,    ├─ AlpacaPaper (stage 3, not built)
                                                FIFO book, ledger               └─ Live*       (stage 5, not built,
                                                                                    separate executor process)
```

| Requirement (Matt) | Design | Built in simulation? |
|---|---|---|
| Separate paper and live environments | `environment` is in the limits, the broker and the approval, and all three must agree. Different ledgers, state dirs and (later) hosts and keys. `make_broker("live")` raises. Limits for "live" are refused | Yes (live refused) |
| Restricted account permissions | Dedicated account/sub-portfolio used only by SharpStack. Coinbase: `view`+`trade` only, IP-allowlisted. Alpaca: Crypto Wallets API never enabled | Design only |
| No withdrawal/transfer permission for automation | Keys without transfer scope; the code has no deposit/withdraw call that strategy code can reach (tested). Solana: the balance cap is the only bound, so a Solana wallet comes last | Yes (code path); broker side at account setup |
| Manual funding and withdrawals | `deposit()` is a human action recorded in the ledger; strategies cannot call it (tested). No withdraw function exists | Yes |
| Deterministic risk and sizing | Capital at risk = min(equity, max_account_equity). Per-symbol cap, gross cap ≤ 1 (no leverage), long-only, $ order cap, orders/day, daily turnover, a 2% no-churn threshold, sells before buys | Yes |
| Hard capital exposure limits | `config/capital/limits.json`; values outside allowed ranges (leverage, shorts) fail validation | Yes |
| Emergency shutdown | HALT file (anyone can create it), automatic halts on drawdown, daily loss, missing price and reconciliation break. A halted account trades nothing. Resume needs a human approval naming the halt's ledger seq, with the HALT file removed. `emergency_flatten` works while halted | Yes |
| Transaction reconciliation | Every step compares SharpStack's own FIFO book with the broker's separate record (positions valued at marks, and cash). A break over $0.01 halts | Yes (vs SimBroker); later vs broker statements and fills endpoint |
| Realized and unrealized P/L | FIFO lots, costs inside basis and proceeds | Yes |
| Tax reporting and history | `tax_lots.csv` (Form 8949-style: description, acquired, sold, proceeds, basis, gain, short/long) and `transactions.csv` incl. deposits. Reconcile to the broker's 1099 each year. Not tax advice: wash-sale and crypto treatment are for Matt's tax preparer | Yes |
| Secure credential storage outside the agent and source code | Keys live only in an OS keychain / password-manager vault on the machine that runs the executor. They are read by a small executor process that is not in this repo and that no AI agent session can read. Never in env files, CI or the repo. The safety test fails on key-like strings, credential handling or order endpoints in code | Design + existing safety tests |
| Explicit human authorization for live and limit changes | Limits take effect only if `approvals/capital/*.json` names the SHA-256 of that exact limits file. Any edit breaks the match. Agents never write approvals; Matt merges them. Live needs a separate written authorization and a new review (stage 5) | Yes (hash-matched approval) |

## 3. Staged path to live: each stage must be earned

| Stage | What runs | Entry criteria | Status |
|---|---|---|---|
| 0. Research | Walk-forward, gates v2.1 | n/a | Running. 0 of 4 qualified |
| 1. Simulated capital (this PR) | Frozen strategies replayed through `CapitalAccount` | Code + tests | **Built** |
| 2. Forward paper with capital layer | Daily paper book + capital layer, 1+ qualified strategy | A strategy passes every gate, and the Verifier reproduces it independently. Matt approves the paper limits file | Waiting for a qualified strategy |
| 3. Broker paper shadow | Same decisions sent to the Alpaca paper API. Reconcile our fills vs theirs | 90+ days of stage 2 with no reconciliation break. Matt opens the Alpaca paper account and stores the paper key himself | Not built |
| 4. Live readiness review | Independent review of code, logs and results | Stage 2 forward result statistically consistent with research (pre-registered test), tracking error vs Alpaca paper under a stated bound, no unexplained halts | Not built |
| 5. Live, small | Separate executor, view+trade key, hard balance cap (e.g. $500-$1,000) | Matt's written authorization of venue, limits file hash and cap. Funds deposited by Matt | Not built and not permitted now |
| 6. Scale | Raise the cap in steps | Each step a new approved limits file, after N months live within tolerance | n/a |

## 4. What the replay shows (machinery rehearsal, not evidence of edge)

`python -m sharpstack capital-replay <strategy> --from 2025-12-01`, $1,000 deposit, shipped
limits (50% max per symbol, $500 max order, 25% max drawdown, 10% max daily loss), research cost
model, holdout period 2025-12-01 to 2026-12-03:

| Strategy (frozen holdout pick) | Final equity | Realized | Unrealized | Fills | Halt |
|---|---|---|---|---|---|
| tsmom_btc(sma=50) | $1,072.81 | +$72.81 | $0 | 27 | none |
| breakout(entry=55,exit=10,stop=0.15) | $1,084.82 | +$84.82 | $0 | 191 | none |
| xs_mom(k=5,lookback=14,trend_filter=True) | $1,159.84 | +$424.02 | -$264.18 | 347 | **max drawdown, 2026-11-01**; no trading after |
| bench_btc_hold (capped at 50%) | $811.48 | -$34.88 | -$153.65 | 30 | none |

Every step reconciled (0 breaks). These strategies failed the research gates; the replay only
exercises sizing, limits, halts, reconciliation and tax output. The 50% per-symbol cap halves
BTC-only strategies' exposure, which is a limits choice for Matt, not a research result.

## 5. Not done, and not to be done without Matt
- No account, key, deposit, live adapter or live host in code. The safety test enforces this.
- The shipped `config/capital/limits.json` is **not approved** (there is no approval file), so
  `load_approved()` refuses it. That is deliberate: Matt approves limits when stage 2 starts.

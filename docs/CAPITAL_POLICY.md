# Capital Management Policy (APPROVED, revision 2)

Status: **APPROVED by Matt, 2026-12-10 13:17Z, revision 2, as governance parameters only; in force when he merges it.**
These are future authorization limits, not permission to deploy capital: no real capital, live key
or live order exists until a strategy completes every promotion stage and Matt authorizes it in writing.** Applies to every account that
SharpStack operates, paper or live. The rules marked **[code]** are enforced by
`sharpstack/capital/` and covered by tests. The rest are Matt's own commitments; the code can't
enforce them.

## 1. Funding
1. Funding is manual only. Matt moves money at the broker himself. No SharpStack component holds
   transfer, deposit or withdrawal permissions, and no code path can initiate a transfer. **[code: no
   such endpoint in the adapter; tests]**
2. Each deposit is recorded only with an approval naming its amount (`approvals/capital/`).
   **[code]**
3. No bank account is linked to any account SharpStack uses until stage 4 (live) is authorized.

## 2. Maximum capital exposure
1. Each account has a hard cap (`max_account_equity_usd`). Equity above the cap is never put at
   risk; it stays idle. **[code]**
2. No leverage: gross exposure ≤ 100% of capital at risk. No short selling, no margin, no
   derivatives. **[code: limits that allow them fail validation]**
3. Per-position, per-order, daily-turnover and orders-per-day caps in the limits file. **[code]**
4. Total live capital across all SharpStack accounts: Matt sets an absolute ceiling before stage 4.
   Initial experimental capital: **$100–$250**, only if the strategy is economically feasible at that
   size (promotion criterion 1.7b and shadow stage at that size) and with Matt's separate written
   approval. Feasibility note (capital tiers, 2026-12-09): at $100–$250 only low-turnover single-asset
   strategies survive venue minimums and fees; multi-asset rotation needs roughly $500–$5,000.
5. Limits take effect only if Matt approved that exact file (SHA-256). Any change needs a new
   approval. **[code]**

## 2b. Live risk limits (provisional, for the first live account)
1. Account drawdown halt: **10%** below the high-water mark; flatten and halt. **[code]**
2. Daily loss halt: **2%** of equity in one day. **[code]**
3. **No automatic resumption** after any risk halt: only Matt resumes, with an approval naming the
   halt. **[code]**
4. Capital increases: at most **50%** per approved scaling step, each a new approved limits file;
   **no automatic capital increase** of any kind. **[code: the cap comes only from an approved file]**
5. **No automatic transition from paper to live**: live execution is a separate adapter and limits
   file that exist only after Matt's written authorization (promotion criteria 3.5). **[code: live
   hosts forbidden by tests/test_safety.py]**
6. Sizing to the limits: a live strategy is sized so its expected halt frequency is stated and
   accepted in the review (measured on BTC 2020–2026: a 2% daily halt fires on 6.3% of days at 50%
   exposure and 1.1% at 25%).
7. No leverage, no margin, no shorts, no derivatives. No agent ever holds deposit, withdrawal or
   transfer permission.

## 3. Profit retention
1. Profits stay in the account by default. Because of 2.1, gains above the cap are not
   reinvested: they accumulate as idle cash. The daily report shows "above capital cap".
   **[code]**
2. Quarterly, Matt decides per account: withdraw the excess, leave it idle, or raise the cap
   (raising the cap is a promotion step, `docs/PROMOTION_CRITERIA.md` 4.x).
3. Realized gains are taxable when realized. The tax lots and transaction history
   (`tax_lots.csv`, `transactions.csv`) are produced from SharpStack's own FIFO book and must be
   reconciled with the broker's 1099 each year. Tax treatment is for Matt's tax preparer.

## 4. Withdrawals
1. Withdrawals are manual only, by Matt at the broker. The system records a withdrawal after the
   fact, with an approval naming the amount, so its books keep reconciling. **[code]**
2. A withdrawal can't exceed uninvested cash; the strategy is not forced to sell to fund one. To
   withdraw more, Matt lowers the cap first. **[code]**

## 5. No automatic replenishment after losses
1. Nothing in SharpStack can add money. **[code: only the CLI calls deposit; test]**
2. No deposit while the account is halted. **[code]**
3. No deposit while equity is below net contributions (deposits minus withdrawals), unless the
   approval states `below_water_exception: true` with a written reason. **[code]**
4. No deposit within 30 days of a drawdown or daily-loss halt, with no exception. **[code]**
5. If the account loses its full cap since inception, the live programme for that strategy ends.
   Restarting is a new decision under the promotion criteria, not a top-up.

## 6. Emergency shutdown
1. Anyone can halt an account by creating the `HALT` file in its state directory, or by disabling
   its workflow. Automatic halts: drawdown limit, daily-loss limit, missing price for a held
   position, and a reconciliation break. **[code]**
2. Drawdown and daily-loss halts also flatten all positions (configurable). A reconciliation break
   does not trade, because the books are in doubt. **[code]**
3. Only Matt resumes, with an approval naming the halt's ledger sequence, after the HALT file is
   removed. **[code]**
4. Live stage: Matt also keeps the broker's own kill switches (revoke key, close positions in
   the broker UI). These work even if every SharpStack component is broken.

## 7. Records
Every deposit, withdrawal, order, fill, fee, reconciliation, halt and resume is appended to a
hash-chained ledger. `python -m sharpstack verify` must pass before and after every run. **[code]**

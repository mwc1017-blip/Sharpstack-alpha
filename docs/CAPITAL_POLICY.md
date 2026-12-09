# Capital Management Policy (DRAFT for Matt's approval)

Status: **draft, 2026-12-08; not in force until Matt approves it.** Applies to every account that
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
   Proposal: start at $1,000; the ceiling should be an amount whose total loss would not affect his
   finances or decisions.
5. Limits take effect only if Matt approved that exact file (SHA-256). Any change needs a new
   approval. **[code]**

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

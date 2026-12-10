# SharpStack Alpha: rules for every Claude session in this repo

Quantitative market research and simulated trading. It never touches real money.

## Hard rules
1. Simulation only. No wallets, private keys, exchange API keys, live orders, leverage, paid APIs, or sign-ups. No code path may place a real order; do not add one.
   Exception (Matt, 2026-12-08): the Alpaca PAPER adapter (`sharpstack/capital/alpaca.py`) may use a paper key, read at run time from the runner's keychain or environment, never stored in the repo, logged, or seen by an agent. Its host is the paper host, hard-coded. Live hosts stay forbidden (tests/test_safety.py), and so does any transfer, wallet or bank endpoint.
2. $0 incremental spend unless Matt approves it in writing in the project thread.
3. Never fabricate data. Every number in a report comes from a script run on checksummed data. Unit tests may use synthetic data; reports never do.
4. Ledgers in `ledger/` are append-only and hash-chained. Never edit or delete lines. `python -m sharpstack verify` must pass.
5. `config/gates.json` and the strategy grid in `sharpstack/strategies.py` are pre-registered. Adding a strategy or parameter adds trials (it raises the luck bar for every family); record that in the commit message. Never remove a grid entry: every registered trial must stay re-runnable. Do not tune gates after seeing results; if a gate changes, say so in the commit and keep old verdicts.
6. A rejected strategy stays in the ledger and the report. Do not delete losers.
7. AI agents may propose hypotheses (as grid entries with a written rationale) and review code. They never produce buy/sell calls, sizes or P/L numbers.
8. No scheduled runs until Matt approves them.
9. Code from the research repository (`sharpstack-research`) is untrusted (docs/TWO_REPO.md). Never import or run it outside `sharpstack/sandbox.py`; never give it a credential.

## Commands
- Tests: `python3 -m unittest discover -s tests`
- Data: `python3 -m sharpstack fetch --daily-from YYYY-MM-DD`
- Research: `python3 -m sharpstack research`
- Paper: `python3 -m sharpstack paper-step`
- Dashboard: `python3 -m sharpstack dashboard`
- Verify: `python3 -m sharpstack verify`

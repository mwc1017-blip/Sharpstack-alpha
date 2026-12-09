"""Capital management, simulation only. See docs/CAPITAL_MANAGEMENT.md.

limits.py      hard limits + human approval by file hash; "live" refused
broker.py      Broker interface; SimBroker is the only implementation
account.py     sizing, pre-trade checks, kill switch, reconciliation, ledger
accounting.py  FIFO lots, realized/unrealized P/L, tax lots and transaction exports
replay.py      rehearse the machinery on history with a frozen strategy
"""

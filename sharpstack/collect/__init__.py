"""Phase 2 forward data collection. See docs/PHASE2.md.

  python -m sharpstack collect [--only a,b] [--expected-every-hours N]

One run records every source once, writes one gz file per source and appends a hash-chained
ledger entry per file. A gap longer than 1.5x the expected interval since the last run is
recorded as a `collect_gap` event (never back-filled: data that was not seen is missing).
"""

from __future__ import annotations

import datetime as dt

from .net import Net
from .sources import COLLECTORS
from .store import Store


def run(only: list[str] | None = None, store: Store | None = None, net: Net | None = None,
        now: dt.datetime | None = None, expected_every_hours: float = 2.0) -> dict:
    store = store or Store()
    net = net or Net()
    now = now or dt.datetime.now(dt.timezone.utc)
    run_id = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    ctx = {"now": now, "run_id": run_id, "expected_every_hours": expected_every_hours}

    last = None
    for rec in store.ledger.records():
        if rec["kind"] == "collect_run":
            last = rec["payload"]["run_id"]
    if last:
        gap_h = (now - dt.datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() / 3600
        if gap_h > 1.5 * expected_every_hours:
            store.ledger.append("collect_gap", {"from": last, "to": run_id, "hours": round(gap_h, 2),
                                                "expected_every_hours": expected_every_hours})

    summary = {"run_id": run_id, "sources": {}}
    for name, fn in COLLECTORS.items():
        if only and name not in only:
            continue
        try:
            recs = fn(net, store, ctx)
            info = store.write(name, run_id, recs)
        except Exception as e:  # a broken collector is recorded; the others still run
            info = {"failed": f"{type(e).__name__}: {e}"[:300]}
        store.ledger.append("collect_file", dict(info, source=name, run_id=run_id))
        summary["sources"][name] = info
    summary["http_calls"] = net.calls
    store.ledger.append("collect_run", summary)
    return summary

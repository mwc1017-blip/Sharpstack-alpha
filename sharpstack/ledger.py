"""Append-only, hash-chained event ledger (JSONL).

Each line: {"seq", "ts_utc", "kind", "payload", "prev", "hash"} where
hash = sha256(canonical json of everything except "hash"). Editing, deleting
or reordering any line breaks the chain and `verify()` reports the first bad seq.

Kinds used: run_started, strategy_registered, strategy_rejected, strategy_accepted,
signal, signal_rejected, order, fill, order_failed, position_closed, risk_event,
kill_switch, data_gate_failed, paper_step.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import time
from pathlib import Path

GENESIS = "0" * 64


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _hash(rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k != "hash"}
    return hashlib.sha256(_canon(body).encode()).hexdigest()


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seq, self._prev = self._tail()

    def _tail(self) -> tuple[int, str]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, GENESIS
        last = None
        with open(self.path) as f:
            for line in f:
                if line.strip():
                    last = line
        rec = json.loads(last)
        return rec["seq"], rec["hash"]

    def append(self, kind: str, payload: dict, ts_utc: str | None = None) -> dict:
        """Exclusive lock + re-read of the tail, so two processes can never interleave a chain
        (2026-12-08: two concurrent research runs did, on an unmerged branch; see commit log)."""
        with open(self.path, "a") as lockf:
            fcntl.flock(lockf, fcntl.LOCK_EX)
            try:
                self._seq, self._prev = self._tail()
                return self._append_locked(kind, payload, ts_utc)
            finally:
                fcntl.flock(lockf, fcntl.LOCK_UN)

    def _append_locked(self, kind: str, payload: dict, ts_utc: str | None) -> dict:
        rec = {
            "seq": self._seq + 1,
            "ts_utc": ts_utc or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "kind": kind,
            "payload": payload,
            "prev": self._prev,
        }
        rec["hash"] = _hash(rec)
        with open(self.path, "a") as f:
            f.write(_canon(rec) + "\n")
        self._seq, self._prev = rec["seq"], rec["hash"]
        return rec

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        with open(self.path) as f:
            return [json.loads(line) for line in f if line.strip()]


def verify(path: Path) -> dict:
    """Return {"ok": bool, "records": n, "first_bad_seq": int|None, "reason": str|None}."""
    prev, n = GENESIS, 0
    path = Path(path)
    if not path.exists():
        return {"ok": True, "records": 0, "first_bad_seq": None, "reason": None}
    with open(path) as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            rec = json.loads(line)
            n += 1
            if rec.get("seq") != i:
                return {"ok": False, "records": n, "first_bad_seq": i, "reason": "seq_gap"}
            if rec.get("prev") != prev:
                return {"ok": False, "records": n, "first_bad_seq": i, "reason": "prev_mismatch"}
            if _hash(rec) != rec.get("hash"):
                return {"ok": False, "records": n, "first_bad_seq": i, "reason": "hash_mismatch"}
            prev = rec["hash"]
    return {"ok": True, "records": n, "first_bad_seq": None, "reason": None, "head": prev}

"""Where recorded observations go.

Layout under the datasets root (env SHARPSTACK_DATASETS, default ./datasets):

  <source>/YYYY/MM/DD/<run_id>.jsonl.gz   one file per source per run, raw responses verbatim
  state/solana_first_seen.jsonl           append-only registry: mint, first time we saw it, where
  ledger/collect.jsonl                    hash-chained: every file's SHA-256, counts, errors, gaps

gzip is written with mtime 0, so a file's hash depends only on its content.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
from pathlib import Path

from ..ledger import Ledger

ROOT = Path(__file__).resolve().parent.parent.parent


def datasets_root() -> Path:
    return Path(os.environ.get("SHARPSTACK_DATASETS", ROOT / "datasets"))


class Store:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or datasets_root())
        self.root.mkdir(parents=True, exist_ok=True)
        self.ledger = Ledger(self.root / "ledger" / "collect.jsonl")

    def write(self, source: str, run_id: str, records: list[dict]) -> dict:
        day = run_id[:10].replace("-", "/")
        path = self.root / source / day / f"{run_id.replace(':', '')}.jsonl.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
            for r in records:
                gz.write((json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n").encode())
        data = buf.getvalue()
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(f"{path} exists with different content; recorded data is never overwritten")
        path.write_bytes(data)
        return {"file": path.relative_to(self.root).as_posix(), "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data), "records": len(records),
                "errors": sum(1 for r in records if r.get("error"))}

    # first-seen registry --------------------------------------------------------------
    @property
    def _seen_path(self) -> Path:
        return self.root / "state" / "solana_first_seen.jsonl"

    def first_seen(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        if self._seen_path.exists():
            for line in self._seen_path.read_text().splitlines():
                if line.strip():
                    r = json.loads(line)
                    out.setdefault(r["mint"], r)
        return out

    def add_first_seen(self, rows: list[dict]) -> None:
        if not rows:
            return
        self._seen_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._seen_path, "a") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")


    # generic append-only state files ----------------------------------------------------
    def read_state(self, name: str) -> list[dict]:
        p = self.root / "state" / name
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]

    def append_state(self, name: str, rows: list[dict]) -> None:
        if not rows:
            return
        p = self.root / "state" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")


def read_records(path: Path) -> list[dict]:
    with gzip.open(path, "rt") as f:
        return [json.loads(line) for line in f if line.strip()]

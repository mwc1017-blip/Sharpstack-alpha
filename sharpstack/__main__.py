"""SharpStack Alpha CLI.

  python -m sharpstack fetch [--daily-from YYYY-MM-DD]   download + checksum-verify data
  python -m sharpstack quality                           data-quality report
  python -m sharpstack research                          walk-forward + holdout + verdicts
  python -m sharpstack paper-init                        freeze the paper book (once)
  python -m sharpstack paper-step                        advance paper trading to newest bar
  python -m sharpstack dashboard                         write reports/dashboard.html
  python -m sharpstack verify                            ledger chains + data checksums
  python -m sharpstack collect [--only a,b]              Phase 2 forward recorders (read-only)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="sharpstack")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--daily-from", default=None)
    f.add_argument("--workers", type=int, default=32)
    f.add_argument("--symbols", default=None, help="comma-separated; default all USDT pairs")
    n = sub.add_parser("note", help="append a human-readable note to a ledger")
    n.add_argument("ledger", choices=["research", "paper"])
    n.add_argument("text")
    pi = sub.add_parser("paper-init")
    pi.add_argument("--supersede", default=None, help="reason; only allowed before the first decision")
    co = sub.add_parser("collect")
    co.add_argument("--only", default=None, help="comma-separated collector names")
    co.add_argument("--expected-every-hours", type=float, default=2.0)
    for c in ("quality", "research", "paper-step", "dashboard", "verify"):
        sub.add_parser(c)
    a = ap.parse_args(argv)

    if a.cmd == "fetch":
        from .data import fetch
        fetch(a.symbols.split(",") if a.symbols else None, workers=a.workers, daily_from=a.daily_from)
    elif a.cmd == "note":
        from .ledger import Ledger
        print(Ledger(ROOT / "ledger" / f"{a.ledger}.jsonl").append("note", {"text": a.text}))
    elif a.cmd == "quality":
        from .market import Panel
        p = Panel.load()
        print(json.dumps({"symbols": len(p.symbols), "first": p.dates[0], "last": p.dates[-1],
                          "bar_failures": p.quality_failures}, indent=1))
    elif a.cmd == "research":
        from .research import run
        run()
    elif a.cmd == "paper-init":
        from .paper import init
        print(json.dumps(init(supersede_reason=a.supersede), indent=1))
    elif a.cmd == "paper-step":
        from .paper import step
        print(json.dumps(step(), indent=1))
    elif a.cmd == "dashboard":
        from .dashboard import build
        print(build())
    elif a.cmd == "verify":
        return verify_all()
    elif a.cmd == "collect":
        from .collect import run as collect_run
        print(json.dumps(collect_run(a.only.split(",") if a.only else None,
                                     expected_every_hours=a.expected_every_hours), indent=1))
    return 0


def verify_all() -> int:
    import hashlib
    from .ledger import verify
    ok = True
    for name in ("research", "paper"):
        r = verify(ROOT / "ledger" / f"{name}.jsonl")
        print(f"ledger/{name}.jsonl: {r}")
        ok &= r["ok"]
    from .collect.store import datasets_root
    cl = datasets_root() / "ledger" / "collect.jsonl"
    if cl.exists():
        r = verify(cl)
        print(f"{cl}: {r}")
        ok &= r["ok"]
    m = ROOT / "data" / "manifest.json"
    if m.exists():
        man = json.loads(m.read_text())
        raw = ROOT / "data" / "raw"
        files = sorted(p for p in raw.rglob("*.zip") if "/1d/" in p.as_posix())  # 1h fill files are verified on fetch
        digest = hashlib.sha256("".join(
            f"{p.relative_to(raw).as_posix()}:{hashlib.sha256(p.read_bytes()).hexdigest()}\n" for p in files
        ).encode()).hexdigest()
        same = digest == man["raw_sha256_digest"]
        print(f"data digest {'matches' if same else 'DIFFERS from'} manifest ({len(files)} files)")
        ok &= same
    rj = ROOT / "reports" / "research.json"
    if rj.exists():
        recs = [json.loads(line) for line in open(ROOT / "ledger" / "research.jsonl")]
        fin = [r for r in recs if r["kind"] == "run_finished"]
        h = hashlib.sha256(rj.read_bytes()).hexdigest()
        same = bool(fin) and fin[-1]["payload"]["report_sha256"] == h
        print(f"reports/research.json {'matches' if same else 'DOES NOT match'} the last run_finished hash")
        ok &= same
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

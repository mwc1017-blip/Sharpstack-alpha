"""SharpStack Alpha CLI.

  python -m sharpstack fetch [--daily-from YYYY-MM-DD]   download + checksum-verify data
  python -m sharpstack quality                           data-quality report
  python -m sharpstack research                          walk-forward + holdout + verdicts
  python -m sharpstack paper-init                        freeze the paper book (once)
  python -m sharpstack paper-step                        advance paper trading to newest bar
  python -m sharpstack dashboard                         write reports/dashboard.html
  python -m sharpstack verify                            ledger chains + data checksums
  python -m sharpstack broker-paper-init --approval FILE  record the paper account's starting balance (Matt)
  python -m sharpstack broker-paper-step                 one Alpaca PAPER lifecycle run
  python -m sharpstack capital-replay STRATEGY_ID --from YYYY-MM-DD   simulated capital rehearsal
  python -m sharpstack collect [--only a,b]              Phase 2 forward recorders (read-only)
  python -m sharpstack screen [--datasets DIR]           multi-venue opportunity screen
  python -m sharpstack loop [--datasets DIR]             deterministic research loop: screen, due analyses, task queue
  python -m sharpstack budget [--storage DIR]            Actions minutes/storage guard; prints full|essential|paused
"""

from __future__ import annotations

import argparse
import re
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    args_in = sys.argv[1:] if argv is None else argv
    if args_in[:1] == ["submissions"]:   # research-repo submissions (sharpstack/submissions.py)
        from .submissions import main as sub_main
        return sub_main(args_in[1:])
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
    bi = sub.add_parser("broker-paper-init")
    bi.add_argument("--approval", required=True, help="approvals/capital/<file>.json of type deposit")
    sub.add_parser("broker-paper-step")
    cr = sub.add_parser("capital-replay")
    cr.add_argument("strategy")
    cr.add_argument("--from", dest="start", default="2025-12-01")
    cr.add_argument("--deposit", type=float, default=1000.0)
    cr.add_argument("--out", default=None)
    co = sub.add_parser("collect")
    co.add_argument("--only", default=None, help="comma-separated collector names")
    co.add_argument("--expected-every-hours", type=float, default=2.0)
    lo = sub.add_parser("loop")
    lo.add_argument("--datasets", default=None)
    bu = sub.add_parser("budget")
    bu.add_argument("--storage", default=None)
    bu.add_argument("--out", default=None)
    sc = sub.add_parser("screen")
    sc.add_argument("--datasets", default=None, help="path to a checkout of the datasets branch")
    for c in ("quality", "research", "paper-step", "dashboard", "verify"):
        sub.add_parser(c)
    a = ap.parse_args(argv)

    if a.cmd == "fetch":
        from .data import fetch
        fetch(a.symbols.split(",") if a.symbols else None, workers=a.workers, daily_from=a.daily_from)
    elif a.cmd == "note":
        from .ledger import Ledger
        print(Ledger(ROOT / "ledger" / f"{a.ledger}.jsonl").append("note", {"text": a.text}))
    elif a.cmd == "loop":
        from .loop import run as loop_run
        r = loop_run(Path(a.datasets) if a.datasets else None)
        for k, h, t in r["tasks"]:
            print(f"{k:13} {h:34} {t}")
    elif a.cmd == "budget":
        from .budget import run as budget_run
        r = budget_run(Path(a.out) if a.out else None, a.storage)
        print(r["plan"]["mode"])
        if r["plan"]["only"]:
            print(",".join(r["plan"]["only"]))
    elif a.cmd == "screen":
        from .screen import run as screen_run
        s = screen_run(ROOT, Path(a.datasets) if a.datasets else None)
        for r in s["rows"]:
            print(f"{r['tier']:13} {r['id']:34} {r['why']}")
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
    elif a.cmd == "broker-paper-init":
        print(json.dumps(broker_paper_init(Path(a.approval)), indent=1))
    elif a.cmd == "broker-paper-step":
        from .capital.alpaca import AlpacaPaperBroker, PaperCredentials
        from .market import Panel
        from . import operate
        conf = json.loads(operate.CONF.read_text())
        broker = AlpacaPaperBroker(PaperCredentials.load(), conf["alpaca_symbols"])
        print(json.dumps(operate.step(broker, Panel.load(), conf=conf), indent=1, default=str))
    elif a.cmd == "capital-replay":
        from .capital.replay import run as replay
        out = Path(a.out) if a.out else ROOT / "reports" / "capital" / ("replay_" + re.sub(r"[^A-Za-z0-9]+", "_", a.strategy).strip("_")[:60])
        print(json.dumps(replay(a.strategy, a.start, out, a.deposit), indent=1, default=str))
    elif a.cmd == "collect":
        from .collect import run as collect_run
        print(json.dumps(collect_run(a.only.split(",") if a.only else None,
                                     expected_every_hours=a.expected_every_hours), indent=1))
    return 0


def broker_paper_init(approval_path: Path) -> dict:
    """Matt's one-time step: record the paper account's starting balance as a manual deposit.
    Refuses unless the broker shows exactly that cash and no positions."""
    import datetime as dt
    from .capital.account import CapitalAccount
    from .capital.alpaca import AlpacaPaperBroker, PaperCredentials
    from .capital.limits import load_approved
    from . import operate
    conf = json.loads(operate.CONF.read_text())
    appr = json.loads(approval_path.read_text())
    lim, lim_appr = load_approved(operate.LIMITS)
    broker = AlpacaPaperBroker(PaperCredentials.load(), conf["alpaca_symbols"])
    if broker.positions() or abs(broker.cash() - float(appr.get("amount", -1))) > 0.01:
        raise SystemExit("paper account must have no positions and cash equal to the approved amount")
    acct = CapitalAccount(lim, broker, operate.LEDGER, operate.STATE, approval=lim_appr)
    if acct.net_contributions:
        raise SystemExit("already initialised")
    acct.deposit(float(appr["amount"]), dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), appr)
    return {"deposit": appr["amount"], "ledger": str(operate.LEDGER)}


def verify_all() -> int:
    import hashlib
    from .ledger import verify
    ok = True
    for name in ("research", "paper", "broker_paper"):
        if name == "broker_paper" and not (ROOT / "ledger" / "broker_paper.jsonl").exists():
            continue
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

"""Research submissions from the separate research repository (Matt, 2026-12-10, governance option B).

Flow (all in the core repository, by its own code):
  import    `python -m sharpstack submissions import <research-checkout>`: reads
            submissions/<name>/{submission.json, signal.py}. Each new one is checked (static rules,
            naming, grid size, distinctness, novelty) and run in the sandbox; if it passes, a COPY of
            its source and metadata is registered in research/submissions_registry.json and
            research/submissions/<family>/. That registration adds its grid as counted trials.
            Nothing from the research repository is used again after the copy.
  refresh   `python -m sharpstack submissions refresh`: regenerates every registered submission's
            signals in the sandbox into data/signals/ (gitignored) before a research run.
  evaluate  `python -m sharpstack research` includes registered submissions as SignalStrategy
            trials under the core's own gates. A submission family can never qualify before it has
            90 days of data after its registration date (prospective holdout): the research agent
            could see the whole archive, so the core's fixed holdout is not clean for it.
Registered submissions are never removed (CLAUDE.md rule 5). The research repository's own trial
ledger is mirrored and must stay append-only between imports (`check_research_ledger`).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
from pathlib import Path

from .ledger import Ledger, verify
from .sandbox import SignalStrategy, SubmissionRejected, params_key, run_signals, static_check, tmpdir

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "research" / "submissions_registry.json"
STORE = ROOT / "research" / "submissions"
SIGNALS = ROOT / "data" / "signals"
MIRROR = ROOT / "research" / "mirror" / "research_ledger_head.json"
LEDGER = ROOT / "ledger" / "research.jsonl"
REJECTED = ROOT / "research" / "rejected_registry.json"
NAME = re.compile(r"^sub_[a-z0-9_]{2,30}$")
MAX_GRID = 8
MIN_JUSTIFICATION = 150
PROSPECTIVE_DAYS = 90
BENCHMARKS = {"bench_btc_hold", "bench_ew_universe"}
START = "2020-01-01"


def load_registry(path: Path | None = None) -> dict:
    path = path or REGISTRY
    return json.loads(path.read_text()) if path.exists() else {"submissions": []}


def _fingerprint(src: str) -> str:
    import ast
    import importlib.util
    spec = importlib.util.spec_from_file_location("novelty", ROOT / "scripts" / "check_novelty.py")
    nv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nv)
    return hashlib.sha256(ast.dump(nv._Norm().visit(ast.parse(src)), annotate_fields=False).encode()).hexdigest()


def data_methods(src: str) -> list[str]:
    import ast
    from .sandbox import DATA_METHODS
    return sorted({n.attr for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Attribute) and n.attr in DATA_METHODS})


def check_meta(meta: dict, src: str, reg: dict, rejected_families: set[str], grid_families: set[str],
               rejected_reg: dict | None = None) -> list[str]:
    errs = list(static_check(src))
    fam = meta.get("family", "")
    if not NAME.match(fam):
        errs.append("family must match sub_[a-z0-9_]{2,30}")
    if fam in rejected_families or fam in grid_families or any(s["family"] == fam for s in reg["submissions"]):
        errs.append(f"family {fam} already exists (rejected families and registered names are final)")
    grid = meta.get("grid")
    if not isinstance(grid, list) or not grid or len(grid) > MAX_GRID or not all(isinstance(p, dict) for p in grid):
        errs.append(f"grid must be a list of 1..{MAX_GRID} parameter dicts")
    if meta.get("benchmark") not in BENCHMARKS:
        errs.append(f"benchmark must be one of {sorted(BENCHMARKS)}")
    if not isinstance(meta.get("rebalance_every"), int) or not 1 <= meta["rebalance_every"] <= 30:
        errs.append("rebalance_every must be an integer 1..30")
    d = meta.get("distinctness") or {}
    if not isinstance(d.get("nearest_rejected"), list) or len(d.get("justification", "")) < MIN_JUSTIFICATION:
        errs.append(f"distinctness needs nearest_rejected (list) and a >= {MIN_JUSTIFICATION}-char justification")
    for k in ("hypothesis", "rationale", "data"):
        if not meta.get(k):
            errs.append(f"missing {k}")
    if not errs:
        fp = _fingerprint(src)
        same = [s["family"] for s in reg["submissions"] if s["fingerprint"] == fp]
        if same:
            errs.append(f"same mechanism as registered submission(s) {same} (rename)")
        used = set(data_methods(src))
        overlap = [f for f, e in (rejected_reg or {}).items() if used and used <= set(e["data_methods"])]
        overlap += [s["family"] for s in reg["submissions"] if used and used <= set(s.get("data_methods", []))]
        named = set(d.get("nearest_rejected", []))
        if overlap and not named & set(overlap):
            errs.append(f"reads only data already used by {sorted(overlap)}: distinctness.nearest_rejected "
                        "must name one of them and the justification must say what is new")
    return sorted(set(errs))


def check_research_ledger(research_root: Path, mirror: Path | None = None) -> tuple[bool, str, dict | None]:
    """The research repo's trial ledger must verify and extend the head the core saw last time."""
    mirror = mirror or MIRROR
    led = research_root / "ledger" / "trials.jsonl"
    if not led.exists():
        return False, "research ledger/trials.jsonl missing", None
    v = verify(led)
    if not v["ok"]:
        return False, f"research ledger broken: {v}", None
    recs = Ledger(led).records()
    head = {"seq": len(recs), "hash": recs[-1]["hash"] if recs else None}
    if mirror.exists():
        old = json.loads(mirror.read_text())
        if old["seq"] > len(recs) or (old["seq"] and recs[old["seq"] - 1]["hash"] != old["hash"]):
            return False, "research ledger was rewritten since the last import (append-only violated)", head
    return True, "ok", head


def import_submissions(research_root: Path, now: dt.datetime | None = None, run=run_signals) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    ok, why, head = check_research_ledger(research_root)
    out = {"at": now.isoformat(timespec="seconds"), "ledger": why, "registered": [], "refused": []}
    if not ok:
        return out
    from .strategies import research_grid
    rejected_reg = json.loads(REJECTED.read_text())["families"]
    rejected = set(rejected_reg)
    grid_fams = {s.family for s in research_grid(include_submissions=False)}
    reg = load_registry()
    ledger = Ledger(LEDGER)
    for d in sorted((research_root / "submissions").glob("*/")):
        try:
            meta = json.loads((d / "submission.json").read_text())
            src = (d / "signal.py").read_text()
        except (OSError, ValueError) as e:
            out["refused"].append({"dir": d.name, "reasons": [f"unreadable: {type(e).__name__}"]})
            continue
        digest = hashlib.sha256((src + json.dumps(meta, sort_keys=True)).encode()).hexdigest()
        if any(s["digest"] == digest for s in reg["submissions"]):
            continue
        errs = check_meta(meta, src, reg, rejected, grid_fams, rejected_reg)
        if not errs:
            try:
                a = run(src, meta["grid"], meta["rebalance_every"], START, tmpdir())
                b = run(src, meta["grid"], meta["rebalance_every"], START, tmpdir())
                if json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True):
                    errs.append("non-deterministic signals")
            except SubmissionRejected as e:
                errs.append(str(e)[:500])
        if errs:
            out["refused"].append({"dir": d.name, "family": meta.get("family"), "reasons": errs})
            ledger.append("submission_refused", {"dir": d.name, "family": meta.get("family"),
                                                 "digest": digest, "reasons": errs})
            continue
        fam = meta["family"]
        dst = STORE / fam
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "signal.py").write_text(src)
        (dst / "submission.json").write_text(json.dumps(meta, indent=1, sort_keys=True))
        entry = {"family": fam, "digest": digest, "fingerprint": _fingerprint(src), "grid": meta["grid"],
                 "rebalance_every": meta["rebalance_every"], "benchmark": meta["benchmark"],
                 "selection_k": bool(meta.get("selection_k")), "registered_at": now.date().isoformat(),
                 "data_methods": data_methods(src),
                 "hypothesis": meta["hypothesis"]}
        reg["submissions"].append(entry)
        REGISTRY.parent.mkdir(parents=True, exist_ok=True)
        REGISTRY.write_text(json.dumps(reg, indent=1, sort_keys=True) + "\n")
        ledger.append("submission_registered", {k: entry[k] for k in ("family", "digest", "registered_at")}
                      | {"trials_added": len(meta["grid"])})
        out["registered"].append(fam)
    if head:
        MIRROR.parent.mkdir(parents=True, exist_ok=True)
        MIRROR.write_text(json.dumps(head) + "\n")
    return out


def refresh_signals(run=run_signals) -> list[str]:
    done = []
    for s in load_registry()["submissions"]:
        src = (STORE / s["family"] / "signal.py").read_text()
        sig = run(src, s["grid"], s["rebalance_every"], START, tmpdir())
        SIGNALS.mkdir(parents=True, exist_ok=True)
        (SIGNALS / f"{s['family']}.json").write_text(json.dumps(sig, sort_keys=True))
        done.append(s["family"])
    return done


def strategies() -> list:
    """Registered submissions as counted trials. A missing signal file is an error, never a skip."""
    out = []
    for s in load_registry()["submissions"]:
        f = SIGNALS / f"{s['family']}.json"
        if not f.exists():
            raise FileNotFoundError(f"signals for registered submission {s['family']} missing: "
                                    "run `python -m sharpstack submissions refresh`")
        sig = json.loads(f.read_text())
        for p in s["grid"]:
            out.append(SignalStrategy(family=s["family"], params=p, signals=sig[params_key(p)]))
    return out


def prospective_reason(family: str, latest_bar: str) -> str | None:
    for s in load_registry()["submissions"]:
        if s["family"] == family:
            days = (dt.date.fromisoformat(latest_bar) - dt.date.fromisoformat(s["registered_at"])).days
            if days < PROSPECTIVE_DAYS:
                return f"SUBMISSION_PROSPECTIVE_DAYS_{max(days, 0)}_BELOW_{PROSPECTIVE_DAYS}"
    return None


def main(argv: list[str]) -> int:
    if argv[:1] == ["import"] and len(argv) == 2:
        print(json.dumps(import_submissions(Path(argv[1])), indent=1))
        return 0
    if argv[:1] == ["refresh"]:
        print("refreshed:", refresh_signals())
        return 0
    print("usage: python -m sharpstack submissions import <research-checkout> | refresh")
    return 2

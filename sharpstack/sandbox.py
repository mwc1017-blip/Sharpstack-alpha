"""Untrusted research submissions (Matt, 2026-12-10: two-repository separation, governance option B).

A submission comes from the research repository, which an AI agent controls. It is treated as
untrusted code. The core never imports it into a trusted process. It is:

  1. statically checked (`static_check`): one function `signal(v, state, params)`, only `math` and
     `itertools` imports, a small builtin whitelist, no name or attribute that
     starts with "_", no string containing "__", no global/nonlocal/class/async/try-except-all;
  2. executed in a child process (`run_signals`) with an empty environment (no tokens), CPU and
     memory limits, NO NETWORK (new network namespace) and uid nobody, on a read-only copy of the
     code and data without .git; if that isolation cannot be made the run fails closed. The child
     receives only `View` objects, which are point-in-time: the underscore ban
     stops the code from reaching the panel behind the view, so it cannot read past day t;
  3. its output (target weights per decision day) is validated by the parent as data: finite,
     long-only, sum <= 1, known symbols. Run twice; outputs must be identical (determinism).

The core's own engine, costs and gates (gates.json) then evaluate those weights as ordinary trials
(`SignalStrategy`). The submission never touches gates, costs, the ledger or the report.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .strategies import Strategy

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_IMPORTS = {"math", "itertools"}   # statistics is out: statistics.sys reaches os
# Frame/code/generator attributes reach interpreter internals without an underscore.
BANNED_ATTR_PREFIXES = ("gi_", "f_", "co_", "cr_", "ag_", "tb_", "func_", "im_")
BANNED_ATTRS = {"mro", "format_map", "load_module", "modules", "system", "popen"}
SAFE_BUILTINS = ["abs", "all", "any", "bool", "dict", "enumerate", "filter", "float", "int", "len",
                 "list", "map", "max", "min", "range", "reversed", "round", "set", "sorted", "sum",
                 "tuple", "zip", "isinstance", "None", "True", "False", "ValueError", "ZeroDivisionError"]
BANNED_NAMES = {"eval", "exec", "compile", "open", "getattr", "setattr", "delattr", "globals",
                "locals", "vars", "dir", "type", "object", "super", "input", "breakpoint", "help",
                "memoryview", "bytearray", "exit", "quit", "classmethod", "staticmethod", "property",
                "print", "id", "hash", "format", "iter", "next", "callable", "issubclass", "chr", "ord"}
MAX_SOURCE_BYTES = 20_000
DATA_METHODS = {"close", "closes", "ret", "adv", "funding_z", "funding_mean", "oi", "taker_z", "listed_days"}
CPU_SECONDS = 900
MEM_BYTES = 6 * 1024 ** 3


class SubmissionRejected(Exception):
    pass


def static_check(src: str) -> list[str]:
    """Return every rule the source breaks (empty list = passes)."""
    errs = []
    if len(src.encode()) > MAX_SOURCE_BYTES:
        errs.append("source too large")
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return [f"syntax error: {e}"]
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if not any(f.name == "signal" for f in funcs):
        errs.append("no top-level function signal(v, state, params)")
    for n in tree.body:
        if not isinstance(n, (ast.FunctionDef, ast.Import, ast.ImportFrom, ast.Assign, ast.Expr)):
            errs.append(f"top-level {type(n).__name__} not allowed")
        if isinstance(n, ast.Expr) and not (isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)):
            errs.append("top-level expression not allowed (docstrings only)")
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            bad = [a.name for a in n.names if a.name not in ALLOWED_IMPORTS or a.asname]
            if bad:
                errs.append(f"import not allowed: {bad}")
        elif isinstance(n, ast.ImportFrom):
            errs.append(f"from-import not allowed: {n.module}")
        elif isinstance(n, ast.Attribute) and n.attr.startswith("_"):
            errs.append(f"underscore attribute .{n.attr}")
        elif isinstance(n, ast.Attribute) and (n.attr.startswith(BANNED_ATTR_PREFIXES) or n.attr in BANNED_ATTRS):
            errs.append(f"attribute not allowed: .{n.attr}")
        elif isinstance(n, ast.Name) and (n.id.startswith("_") or n.id in BANNED_NAMES):
            errs.append(f"name not allowed: {n.id}")
        elif isinstance(n, ast.arg) and n.arg.startswith("_"):
            errs.append(f"argument not allowed: {n.arg}")
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and "__" in n.value:
            errs.append("string containing '__'")
        elif isinstance(n, (ast.Global, ast.Nonlocal, ast.ClassDef, ast.AsyncFunctionDef, ast.Await,
                            ast.Yield, ast.YieldFrom, ast.Try, ast.With, ast.Raise, ast.Delete)):
            errs.append(f"{type(n).__name__} not allowed")
        elif isinstance(n, ast.FunctionDef) and n.decorator_list:
            errs.append("decorators not allowed")
        elif isinstance(n, ast.JoinedStr):
            errs.append("f-strings not allowed")
    return sorted(set(errs))


NOBODY = 65534
DATA_PARTS = ("bars_1d", "funding_1d", "oi_1d", "taker_1d.json", "manifest.json")


def _probe(pre: list[str]) -> bool:
    """True if `pre` gives a child with no network and (unless net-only) not our uid."""
    code = ("import os,socket;s=socket.socket();s.settimeout(1);"
            "raise SystemExit(0 if s.connect_ex(('1.1.1.1',443)) else 1)")
    try:
        return subprocess.run(pre + [sys.executable, "-c", code], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def isolation_prefix() -> tuple[list[str], str]:
    """Command prefix for untrusted code: new network namespace AND uid nobody (cannot write the
    checkout or read .git credentials). Fails closed. Net-only isolation is accepted only when
    SHARPSTACK_ALLOW_NET_ONLY=1 (local tests), never in CI."""
    drop = ["setpriv", f"--reuid={NOBODY}", f"--regid={NOBODY}", "--clear-groups", "--"]
    cands = []
    if os.geteuid() == 0:
        cands.append((["unshare", "-n"] + drop, "net+uid"))
    cands.append((["sudo", "-n", "unshare", "-n"] + drop, "net+uid"))
    if os.environ.get("SHARPSTACK_ALLOW_NET_ONLY") == "1" and not os.environ.get("CI"):
        cands.append((["unshare", "-rn"], "net-only"))
    for pre, kind in cands:
        if shutil.which(pre[0]) and _probe(pre):
            return pre, kind
    raise SubmissionRejected("cannot create an isolated sandbox (no network + separate uid); refusing to run untrusted code")


def _ro_tree(base: Path) -> Path:
    """Copy the code (no .git, no tokens) and the data the panel needs into a tree the child can
    read but not write."""
    shutil.copytree(ROOT / "sharpstack", base / "code" / "sharpstack",
                    ignore=shutil.ignore_patterns("__pycache__"))
    data = Path(os.environ.get("SHARPSTACK_DATA", ROOT / "data"))
    for part in DATA_PARTS:
        src = data / part
        if src.is_dir():
            shutil.copytree(src, base / "data" / part)
        elif src.exists():
            (base / "data").mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, base / "data" / part)
    for d, dirs, files in os.walk(base):
        os.chmod(d, 0o755)
        for f in files:
            os.chmod(os.path.join(d, f), 0o444)
    return base


def run_signals(src: str, grid: list[dict], rebalance_every: int, start: str, workdir: Path) -> dict:
    """Run the submission in the sandbox; return {params_key: {date: {sym: w}}}, validated."""
    errs = static_check(src)
    if errs:
        raise SubmissionRejected("; ".join(errs))
    pre, kind = isolation_prefix()
    base = Path(tempfile.mkdtemp(prefix="sharpstack-ro-"))
    try:
        _ro_tree(base)
        os.chmod(base, 0o755)
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "submission.py").write_text(src)
        (workdir / "job.json").write_text(json.dumps({"grid": grid, "rebalance_every": rebalance_every,
                                                       "start": start}))
        os.chmod(workdir, 0o777)
        out = workdir / "signals.json"
        boot = ("import sys; sys.path.insert(0, %r); from sharpstack.sandbox_child import main; main(sys.argv[1])"
                % str(base / "code"))
        env = {"PATH": "/usr/bin:/bin", "SHARPSTACK_DATA": str(base / "data"), "LANG": "C.UTF-8", "HOME": "/nonexistent"}
        r = subprocess.run(pre + [sys.executable, "-I", "-c", boot, str(workdir)], env=env, cwd=workdir,
                           capture_output=True, text=True, timeout=CPU_SECONDS + 60, preexec_fn=_limits)
        if r.returncode != 0 or not out.exists():
            last = (r.stderr.strip().splitlines() or ["no output"])[-1][:300]
            raise SubmissionRejected(f"sandbox run failed (rc {r.returncode}, {kind}): {last}")
        return validate_signals(json.loads(out.read_text()), grid)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _limits():
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (MEM_BYTES, MEM_BYTES))
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))


def params_key(p: dict) -> str:
    return json.dumps(p, sort_keys=True)


def validate_signals(sig: dict, grid: list[dict]) -> dict:
    """Treat the child's output as untrusted data."""
    from .market import Panel
    syms = set(Panel.load().symbols) if (ROOT / "data").exists() else None
    if not isinstance(sig, dict) or set(sig) != {params_key(p) for p in grid}:
        raise SubmissionRejected("signals do not match the declared grid")
    for k, by_date in sig.items():
        if not isinstance(by_date, dict):
            raise SubmissionRejected("bad signal format")
        for d, w in by_date.items():
            if w is None:
                continue
            if not isinstance(w, dict):
                raise SubmissionRejected(f"{k} {d}: weights must be a dict or null")
            tot = 0.0
            for s, x in w.items():
                if not isinstance(s, str) or (syms is not None and s not in syms):
                    raise SubmissionRejected(f"{k} {d}: unknown symbol {s!r}")
                if not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0:
                    raise SubmissionRejected(f"{k} {d}: weight must be finite and >= 0 (long only)")
                tot += x
            if tot > 1.0 + 1e-9:
                raise SubmissionRejected(f"{k} {d}: weights sum {tot:.4f} > 1 (no leverage)")
    return sig


@dataclass(kw_only=True)
class SignalStrategy(Strategy):
    """A validated submission's pre-computed weights, replayed by the core engine."""

    family: str = "submission"
    signals: dict = field(default_factory=dict, repr=False)

    def targets(self, v, holdings, state):
        w = self.signals.get(v.date)
        return None if w is None else dict(w)


def submission_digest(src: str, meta: dict) -> str:
    return hashlib.sha256((src + "\n" + json.dumps(meta, sort_keys=True)).encode()).hexdigest()


def tmpdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="sharpstack-sub-"))

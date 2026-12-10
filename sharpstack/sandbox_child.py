"""Child process for untrusted submissions (see sandbox.py). Runs with no network, an empty
environment and resource limits. Loads the market panel with trusted code, then calls the
submission's signal(v, state, params) with point-in-time View objects only."""
import builtins
import json
import sys
from pathlib import Path

from .sandbox import ALLOWED_IMPORTS, SAFE_BUILTINS


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if name not in ALLOWED_IMPORTS or level:
        raise ImportError(name)
    return builtins.__import__(name)


def main(workdir: str) -> None:
    w = Path(workdir)
    job = json.loads((w / "job.json").read_text())
    src = (w / "submission.py").read_text()
    from . import altdata, funding
    from .market import Panel, View
    p = Panel.load()
    funding.attach(p, funding.load())
    altdata.attach(p, altdata.load_oi(), altdata.load_taker())
    safe = {k: getattr(builtins, k) for k in SAFE_BUILTINS if hasattr(builtins, k)}
    safe.update({"None": None, "True": True, "False": False, "__import__": _import})
    g = {"__builtins__": safe, "__name__": "submission"}
    exec(compile(src, "submission.py", "exec"), g)
    sig = g["signal"]
    i0 = next(i for i, d in enumerate(p.dates) if d >= job["start"]) - 1
    out = {}
    for params in job["grid"]:
        state, by_date = {}, {}
        for t in range(i0, len(p.dates)):
            if (t - i0) % job["rebalance_every"]:
                continue
            r = sig(View(p, t), state, dict(params))
            by_date[p.dates[t]] = None if r is None else {str(k): float(v) for k, v in dict(r).items()}
        out[json.dumps(params, sort_keys=True)] = by_date
    (w / "signals.json").write_text(json.dumps(out, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1])

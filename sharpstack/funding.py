"""Binance USD-M perpetual funding rates (E1), from the public archive, checksum-verified.

Daily funding for a symbol = sum of the funding prints whose calc_time falls in that UTC day.
A print at 00:00 UTC of day D+1 belongs to D+1, so a decision at the close of D (00:00 D+1)
never sees it: only prints strictly before the close are used. Summing per day keeps the value
comparable when a contract's funding interval changes (8h -> 4h -> 1h).

Signal (pre-registered in docs/PHASE2.md, E1 addendum):
  m7(t)  = mean of daily funding over days t-6..t
  z(t)   = (m7(t) - mean(H)) / sd(H),  H = m7 over days t-365..t-1 (needs >= 180 values)
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import data as D

PREFIX = "data/futures/um/monthly/fundingRate/{perp}/"
FUND_DIR = D.DATA / "funding_1d"
MANIFEST = D.DATA / "funding_manifest.json"
Z_WINDOW = 7
Z_HIST = 365
Z_MIN_HIST = 180


def perp_for(spot: str, available: set[str]) -> str | None:
    """Spot symbol -> its USD-M perpetual (same name, or the 1000x contract for small-priced coins)."""
    for cand in (spot, "1000" + spot, "1000000" + spot):
        if cand in available:
            return cand
    return None


def parse_funding(blob: bytes) -> dict[str, float]:
    daily: dict[str, float] = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for name in z.namelist():
            for rec in csv.reader(io.TextIOWrapper(z.open(name))):
                if not rec or not rec[0].strip().isdigit():
                    continue
                d = dt.datetime.fromtimestamp(int(rec[0]) / 1000, dt.timezone.utc).date().isoformat()
                daily[d] = daily.get(d, 0.0) + float(rec[-1])
    return daily


def fetch(spot_symbols: list[str], workers: int = 32, log=print) -> dict:
    prefixes, _ = D._list("data/futures/um/monthly/fundingRate/")
    available = {p.rstrip("/").split("/")[-1] for p in prefixes}
    mapping = {s: perp_for(s, available) for s in sorted(spot_symbols)}
    keys: list[tuple[str, str]] = []
    for spot, perp in mapping.items():
        if perp:
            _, ks = D._list(PREFIX.format(perp=perp))
            keys += [(spot, k) for k in ks if k.endswith(".zip")]
    log(f"funding: {sum(1 for p in mapping.values() if p)} of {len(mapping)} symbols have perps; {len(keys)} files")
    with ThreadPoolExecutor(workers) as ex:
        got = list(ex.map(lambda sk: (sk[0],) + D._fetch_verified(sk[1]), keys))
    per: dict[str, dict[str, float]] = {}
    status: dict[str, int] = {}
    shas = []
    for spot, key, blob, st in got:
        status[st] = status.get(st, 0) + 1
        if blob is None:
            continue
        shas.append(f"{key}:{hashlib.sha256(blob).hexdigest()}")
        per.setdefault(spot, {}).update(parse_funding(blob))
    FUND_DIR.mkdir(parents=True, exist_ok=True)
    for spot, daily in per.items():
        (FUND_DIR / f"{spot}.json").write_text(json.dumps(dict(sorted(daily.items())), separators=(",", ":")))
    man = {"source": D.BASE, "mapping": mapping, "files": len(shas), "status": status,
           "digest": hashlib.sha256("\n".join(sorted(shas)).encode()).hexdigest()}
    MANIFEST.write_text(json.dumps(man, indent=1, sort_keys=True))
    log(f"funding: status {status}, digest {man['digest'][:16]}")
    return man


def load(fund_dir: Path | None = None) -> dict[str, dict[str, float]]:
    d = fund_dir or FUND_DIR
    if not d.is_dir():
        return {}
    return {p.stem: json.loads(p.read_text()) for p in sorted(d.glob("*.json"))}


def zscores(dates: list[str], daily: dict[str, float]) -> list[float | None]:
    """z(t) aligned to `dates`. None when the 7-day window or history is incomplete."""
    m7: list[float | None] = []
    for i, d in enumerate(dates):
        win = [daily.get(dates[j]) for j in range(i - Z_WINDOW + 1, i + 1)] if i >= Z_WINDOW - 1 else [None]
        m7.append(sum(win) / Z_WINDOW if all(x is not None for x in win) else None)
    out: list[float | None] = []
    for i, x in enumerate(m7):
        if x is None:
            out.append(None)
            continue
        hist = [h for h in m7[max(0, i - Z_HIST):i] if h is not None]
        if len(hist) < Z_MIN_HIST:
            out.append(None)
            continue
        mu = sum(hist) / len(hist)
        sd = math.sqrt(sum((h - mu) ** 2 for h in hist) / (len(hist) - 1))
        out.append((x - mu) / sd if sd > 0 else None)
    return out


def rolling_mean(dates: list[str], daily: dict[str, float], L: int) -> list[float | None]:
    """H12: mean daily funding over the L days ending at t (all L required); known at close t."""
    out: list[float | None] = [None] * len(dates)
    for i in range(L - 1, len(dates)):
        w = [daily.get(dates[j]) for j in range(i - L + 1, i + 1)]
        if all(x is not None for x in w):
            out[i] = sum(w) / L
    return out


def attach(panel, funding: dict[str, dict[str, float]]) -> None:
    panel.funding_z = {s: zscores(panel.dates, f) for s, f in funding.items() if s in panel.bars}
    panel.funding_mean = {L: {s: rolling_mean(panel.dates, f, L) for s, f in funding.items() if s in panel.bars}
                          for L in (7, 30)}

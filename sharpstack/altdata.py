"""E2 and E3 inputs: open interest (Binance USD-M metrics archive) and taker-buy share
(already inside every cached spot kline). All values are known at the daily close they are
dated to; nothing here reads a later day.

E2: oi(D) = sum_open_interest of the last 5-minute snapshot stamped on UTC day D.
E3: share_L(t) = taker-buy quote volume / quote volume over the L days ending at t;
    z_L(t) = (share_L(t) - mean H) / sd H, H = share_L over the previous 90 days (>= 60 values).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import data as D

OI_DIR = D.DATA / "oi_1d"
OI_MANIFEST = D.DATA / "oi_manifest.json"
TAKER_FILE = D.DATA / "taker_1d.json"
OI_HIST, OI_MIN_HIST = 365, 180
TK_HIST, TK_MIN_HIST = 90, 60


# ---------------- E2: open interest ----------------

def parse_metrics(blob: bytes) -> tuple[str, float] | None:
    last = None
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for name in z.namelist():
            for rec in csv.reader(io.TextIOWrapper(z.open(name))):
                if not rec or not rec[0][:2].isdigit():
                    continue
                if last is None or rec[0] >= last[0]:
                    try:
                        last = (rec[0], float(rec[2]))
                    except ValueError:
                        continue
    return (last[0][:10], last[1]) if last else None


def fetch_oi(perp: str = "BTCUSDT", workers: int = 32, log=print) -> dict:
    _, keys = D._list(f"data/futures/um/daily/metrics/{perp}/")
    keys = [k for k in keys if k.endswith(".zip")]
    with ThreadPoolExecutor(workers) as ex:
        got = list(ex.map(D._fetch_verified, keys))
    daily, status, shas = {}, {}, []
    for key, blob, st in got:
        status[st] = status.get(st, 0) + 1
        if blob is None:
            continue
        shas.append(f"{key}:{hashlib.sha256(blob).hexdigest()}")
        r = parse_metrics(blob)
        if r:
            daily[r[0]] = r[1]
    OI_DIR.mkdir(parents=True, exist_ok=True)
    (OI_DIR / f"{perp}.json").write_text(json.dumps(dict(sorted(daily.items())), separators=(",", ":")))
    man = {"perp": perp, "files": len(shas), "status": status, "days": len(daily),
           "digest": hashlib.sha256("\n".join(sorted(shas)).encode()).hexdigest()}
    OI_MANIFEST.write_text(json.dumps(man, indent=1, sort_keys=True))
    log(f"oi {perp}: {status}, {len(daily)} days, digest {man['digest'][:16]}")
    return man


def _pctile_of_last(hist: list[float], x: float) -> float:
    return sum(1 for h in hist if h <= x) / len(hist)


def oi_features(dates: list[str], closes: list[float | None], oi: dict[str, float]) -> list[dict | None]:
    """Per date: 7d OI change percentile vs trailing 365d, |7d return|, trailing median |7d return|."""
    ch, ar = [], []
    for i, d in enumerate(dates):
        a, b = (oi.get(dates[i - 7]) if i >= 7 else None), oi.get(d)
        ch.append(b / a - 1 if a and b else None)
        c0, c1 = (closes[i - 7] if i >= 7 else None), closes[i]
        ar.append(abs(c1 / c0 - 1) if c0 and c1 else None)
    out: list[dict | None] = []
    for i in range(len(dates)):
        if ch[i] is None or ar[i] is None:
            out.append(None)
            continue
        hc = [x for x in ch[max(0, i - OI_HIST):i] if x is not None]
        ha = sorted(x for x in ar[max(0, i - OI_HIST):i] if x is not None)
        if len(hc) < OI_MIN_HIST or len(ha) < OI_MIN_HIST:
            out.append(None)
            continue
        out.append({"oi_pct": _pctile_of_last(hc, ch[i]), "abs_r7": ar[i], "med_abs_r7": ha[len(ha) // 2]})
    return out


# ---------------- E3: taker-buy share ----------------

def build_taker(raw: Path | None = None, log=print) -> dict[str, dict[str, list[float]]]:
    """From cached spot 1d kline zips: {sym: {date: [taker_buy_quote, quote_volume]}}."""
    root = (raw or D.RAW) / "data" / "spot"
    out: dict[str, dict[str, list[float]]] = {}
    files = sorted(root.glob("*/klines/*/1d/*.zip"))
    for p in files:
        sym = p.parts[-3]
        with zipfile.ZipFile(p) as z:
            for name in z.namelist():
                for rec in csv.reader(io.TextIOWrapper(z.open(name))):
                    if not rec or not rec[0].strip().isdigit():
                        continue
                    ts = int(rec[0])
                    if ts > 10**14:
                        ts //= 1000
                    d = time.strftime("%Y-%m-%d", time.gmtime(ts / 1000))
                    out.setdefault(sym, {})[d] = [float(rec[10]), float(rec[7])]
    TAKER_FILE.write_text(json.dumps(out, separators=(",", ":"), sort_keys=True))
    log(f"taker: {len(files)} kline files, {len(out)} symbols")
    return out


def load_taker() -> dict:
    return json.loads(TAKER_FILE.read_text()) if TAKER_FILE.exists() else {}


def taker_z(dates: list[str], tk: dict[str, list[float]], lookback: int) -> list[float | None]:
    n = len(dates)
    rows = [tk.get(d) for d in dates]
    share: list[float | None] = [None] * n
    for i in range(lookback - 1, n):
        win = rows[i - lookback + 1:i + 1]
        if any(r is None for r in win):
            continue
        qv = sum(r[1] for r in win)
        if qv > 0:
            share[i] = sum(r[0] for r in win) / qv
    out: list[float | None] = [None] * n
    s1 = s2 = 0.0
    cnt = 0
    for i in range(n):
        # history window = share[i-TK_HIST : i] (excludes i)
        if i >= 1 and share[i - 1] is not None:
            s1 += share[i - 1]; s2 += share[i - 1] ** 2; cnt += 1
        j = i - TK_HIST - 1
        if j >= 0 and share[j] is not None:
            s1 -= share[j]; s2 -= share[j] ** 2; cnt -= 1
        x = share[i]
        if x is None or cnt < TK_MIN_HIST:
            continue
        mu = s1 / cnt
        var = (s2 - cnt * mu * mu) / (cnt - 1)
        if var > 1e-18:
            out[i] = (x - mu) / math.sqrt(var)
    return out


def load_hourly() -> dict:
    return json.loads(HOURLY_FILE.read_text()) if HOURLY_FILE.exists() else {}


def attach_hourly(panel, hourly: dict) -> None:
    panel.hourly_open = {s: {d: {int(h): px for h, px in v.items()} for d, v in days.items()}
                         for s, days in hourly.items() if s in panel.bars}


def attach(panel, oi: dict[str, dict[str, float]] | None = None, taker: dict | None = None) -> None:
    if oi:
        for perp, series in oi.items():
            sym = perp  # BTCUSDT perp <-> BTCUSDT spot
            if sym in panel.bars:
                closes = [b.close if b and b.good else None for b in panel.bars[sym]]
                panel.oi_feat[sym] = oi_features(panel.dates, closes, series)
    if taker:
        for L in (1, 3, 7):
            panel.taker_z[L] = {s: taker_z(panel.dates, tk, L) for s, tk in taker.items() if s in panel.bars}


def load_oi() -> dict[str, dict[str, float]]:
    if not OI_DIR.is_dir():
        return {}
    return {p.stem: json.loads(p.read_text()) for p in sorted(OI_DIR.glob("*.json"))}


# ---------------- E3 as registered: hourly opens ----------------
HOURLY_FILE = D.DATA / "hourly_open.json"
HOURLY_MANIFEST = D.DATA / "hourly_manifest.json"


def parse_hourly_opens(blob: bytes, hours=(1, 2)) -> dict[str, dict[int, float]]:
    out: dict[str, dict[int, float]] = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for name in z.namelist():
            for rec in csv.reader(io.TextIOWrapper(z.open(name))):
                if not rec or not rec[0].strip().isdigit():
                    continue
                ts = int(rec[0])
                if ts > 10**14:
                    ts //= 1000
                t = time.gmtime(ts / 1000)
                if t.tm_hour in hours and t.tm_min == 0:
                    out.setdefault(time.strftime("%Y-%m-%d", t), {})[t.tm_hour] = float(rec[1])
    return out


def fetch_hourly_opens(symbols: list[str], start_month: str = "2019-12", workers: int = 32, log=print) -> dict:
    def keys_for(s):
        out = []
        _, ks = D._list(f"data/spot/monthly/klines/{s}/1h/")
        out += [(s, k) for k in ks if k.endswith(".zip") and k.rsplit("-1h-", 1)[-1][:-4] >= start_month]
        # daily files only for the month not yet in a monthly file: start listing past older keys
        pre = f"data/spot/daily/klines/{s}/1h/"
        body = D._get(f"{D.BASE}?prefix={pre}&marker={pre}{s}-1h-2026-11-30.zip.CHECKSUM").decode()
        import re as _re
        out += [(s, k) for k in _re.findall(r"<Key>([^<]+)</Key>", body) if k.endswith(".zip")]
        return out

    with ThreadPoolExecutor(workers) as ex:
        keys = [k for ks in ex.map(keys_for, symbols) for k in ks]
    log(f"hourly: {len(keys)} files for {len(symbols)} symbols")
    with ThreadPoolExecutor(workers) as ex:
        got = list(ex.map(lambda sk: (sk[0],) + D._fetch_verified(sk[1]), keys))
    opens: dict[str, dict[str, dict[int, float]]] = {}
    status, shas = {}, []
    for s, key, blob, st in got:
        status[st] = status.get(st, 0) + 1
        if blob is None:
            continue
        shas.append(f"{key}:{hashlib.sha256(blob).hexdigest()}")
        for d, v in parse_hourly_opens(blob).items():
            opens.setdefault(s, {}).setdefault(d, {}).update(v)
    HOURLY_FILE.write_text(json.dumps(opens, separators=(",", ":"), sort_keys=True))
    man = {"files": len(shas), "status": status, "symbols": len(opens),
           "digest": hashlib.sha256("\n".join(sorted(shas)).encode()).hexdigest()}
    HOURLY_MANIFEST.write_text(json.dumps(man, indent=1, sort_keys=True))
    log(f"hourly: {status}, digest {man['digest'][:16]}")
    return man

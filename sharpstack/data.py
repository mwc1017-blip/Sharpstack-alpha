"""Market data: Binance public bulk archive (data.binance.vision), daily spot klines.

Every file is verified against the SHA-256 that Binance publishes next to it
(``<file>.CHECKSUM``). A file whose checksum does not match is refused and
recorded; nothing unverified enters the bar store.

The archive keeps symbols after they are delisted, so the universe built from
it is not survivorship-biased: every USDT pair that ever traded is listed.

Network: stdlib urllib only, honouring HTTPS_PROXY. Base URL can be overridden
with SHARPSTACK_BINANCE_BASE (e.g. https://data.binance.vision on a home machine).
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("SHARPSTACK_DATA", ROOT / "data"))
RAW = DATA / "raw"
BARS = DATA / "bars_1d"
BASE = os.environ.get(
    "SHARPSTACK_BINANCE_BASE",
    "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision",
)
PREFIX = "data/spot/{period}/klines/{sym}/1d/"

# Quote-currency or pegged assets: not tradeable "risk" assets for these strategies.
STABLE_BASES = {
    "USDC", "BUSD", "TUSD", "USDP", "PAX", "DAI", "FDUSD", "USDS", "USDSB", "SUSD",
    "UST", "USTC", "EUR", "GBP", "AUD", "TRY", "BRL", "RUB", "AEUR", "EURI", "PAXG",
    "BKRW", "IDRT", "BIDR", "NGN", "UAH", "ZAR", "VAI", "XUSD", "USD1", "BFUSD", "RLUSD",
}
LEVERAGED = re.compile(r"(UP|DOWN|BULL|BEAR)USDT$")


def _get(url: str, retries: int = 4) -> bytes:
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            if attempt == retries - 1:
                raise
        except Exception:  # IncompleteRead, URLError, timeouts: retry then raise
            if attempt == retries - 1:
                raise
        time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def _list(prefix: str, delimiter: bool = True) -> tuple[list[str], list[str]]:
    """List an S3 prefix: returns (sub-prefixes, keys)."""
    prefixes: list[str] = []
    keys: list[str] = []
    marker = ""
    while True:
        url = f"{BASE}?prefix={prefix}&marker={marker}" + ("&delimiter=/" if delimiter else "")
        body = _get(url).decode()
        prefixes += re.findall(r"<Prefix>([^<]+/)</Prefix>", body)[0:]
        keys += re.findall(r"<Key>([^<]+)</Key>", body)
        if "<IsTruncated>true" not in body:
            break
        nm = re.search(r"<NextMarker>([^<]+)</NextMarker>", body)
        marker = nm.group(1) if nm else (keys[-1] if keys else prefixes[-1])
    prefixes = [p for p in prefixes if p != prefix]
    return prefixes, keys


def list_usdt_symbols() -> list[str]:
    prefixes, _ = _list("data/spot/monthly/klines/")
    syms = sorted({p.rstrip("/").split("/")[-1] for p in prefixes})
    out = []
    for s in syms:
        if not re.fullmatch(r"[A-Z0-9]+USDT", s) or LEVERAGED.search(s):
            continue
        if s[:-4] in STABLE_BASES:
            continue
        out.append(s)
    return out


def _fetch_verified(key: str) -> tuple[str, bytes | None, str]:
    """Download key + its CHECKSUM; return (key, bytes or None, status)."""
    dest = RAW / key
    if dest.exists():
        return key, dest.read_bytes(), "cached"
    try:
        blob = _get(f"{BASE}/{key}")
        chk = _get(f"{BASE}/{key}.CHECKSUM").decode().split()[0]
    except urllib.error.HTTPError as e:
        return key, None, f"http_{e.code}"
    except Exception as e:  # network failure: recorded, never silently ignored
        return key, None, f"error_{type(e).__name__}"
    got = hashlib.sha256(blob).hexdigest()
    if got != chk:
        return key, None, "checksum_mismatch"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(blob)
    return key, blob, "ok"


def _parse_zip(blob: bytes) -> list[dict]:
    rows = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for name in z.namelist():
            for rec in csv.reader(io.TextIOWrapper(z.open(name))):
                if not rec or not rec[0].strip().lstrip("-").isdigit():
                    continue  # header row (some files have one)
                ts = int(rec[0])
                if ts > 10**14:  # Binance switched spot timestamps to microseconds in 2025
                    ts //= 1000
                rows.append({
                    "date": time.strftime("%Y-%m-%d", time.gmtime(ts / 1000)),
                    "open": float(rec[1]), "high": float(rec[2]), "low": float(rec[3]),
                    "close": float(rec[4]), "volume": float(rec[5]),
                    "quote_volume": float(rec[7]), "trades": int(rec[8]),
                })
    return rows


def _add_day(d: str) -> str:
    return (datetime.date.fromisoformat(d) + datetime.timedelta(days=1)).isoformat()


def _month_back(day: str, n: int) -> str:
    y, m = int(day[:4]), int(day[5:7]) - n
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}-01"


def _next_month_start(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return f"{y:04d}-{m:02d}-01"


def fetch(symbols: list[str] | None = None, workers: int = 24, daily_from: str | None = None,
          log=print) -> dict:
    """Download monthly (and recent daily) 1d klines for symbols; rebuild bar files.

    Returns a manifest dict that is also written to data/manifest.json.
    """
    explicit_symbols = symbols is not None
    symbols = symbols or list_usdt_symbols()
    log(f"symbols: {len(symbols)}")

    list_failures: dict[str, str] = {}

    def keys_for(sym: str) -> list[str]:
        try:
            return _keys_for(sym)
        except Exception as e:  # recorded in the manifest, never silently dropped
            list_failures[sym] = type(e).__name__
            return []

    def _keys_for(sym: str) -> list[str]:
        _, ks = _list(PREFIX.format(period="monthly", sym=sym), delimiter=False)
        ks = [k for k in ks if k.endswith(".zip")]
        if daily_from and ks:
            # Daily files after the last published monthly archive, for symbols still trading
            # recently. Keys are constructed; a 404 means not published (or delisted) and is
            # recorded in the manifest as such.
            last_month = max(k[-11:-4] for k in ks)
            d = _next_month_start(last_month)
            if d >= _month_back(daily_from, 2):
                today = time.strftime("%Y-%m-%d", time.gmtime())
                while d < today:
                    ks.append(PREFIX.format(period="daily", sym=sym) + f"{sym}-1d-{d}.zip")
                    d = _add_day(d)
        return ks

    with ThreadPoolExecutor(workers) as ex:
        all_keys = [k for ks in ex.map(keys_for, symbols) for k in ks]
    log(f"files listed: {len(all_keys)}")
    statuses: dict[str, str] = {}
    blobs: dict[str, bytes] = {}
    with ThreadPoolExecutor(workers) as ex:
        for key, blob, status in ex.map(_fetch_verified, all_keys):
            statuses[key] = status
            if blob is not None:
                blobs[key] = blob
    BARS.mkdir(parents=True, exist_ok=True)
    per_sym: dict[str, dict[str, dict]] = {}
    for key in sorted(blobs):
        sym = key.split("/")[4]
        for row in _parse_zip(blobs[key]):
            per_sym.setdefault(sym, {})[row["date"]] = row  # daily files override monthly dupes
    for sym, rows in per_sym.items():
        write_bars(sym, [rows[d] for d in sorted(rows)])
    bad = {k: s for k, s in statuses.items() if s not in ("ok", "cached")}
    if not explicit_symbols:
        # A full fetch defines the 1d archive: drop cached 1d files it no longer uses (daily files
        # superseded by a monthly archive, delisted symbols). Without this a restored runner cache
        # holds files outside the manifest and `verify` fails (found in the 2026-12-09 e2e test).
        keep = set(blobs)
        pruned = [q for q in RAW.rglob("*.zip") if "/1d/" in q.as_posix() and "/spot/" in q.as_posix()
                  and q.relative_to(RAW).as_posix() not in keep]
        for q in pruned:
            q.unlink()
        log(f"pruned {len(pruned)} cached 1d files outside this fetch")
    manifest = {
        "source": BASE,
        "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "symbols": len(per_sym),
        "files": len(all_keys),
        "files_verified": len(blobs),
        "files_refused": bad,
        "symbols_listing_failed": list_failures,
        "raw_sha256_digest": hashlib.sha256(
            "".join(f"{k}:{hashlib.sha256(blobs[k]).hexdigest()}\n" for k in sorted(blobs)).encode()
        ).hexdigest(),
    }
    (DATA / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    log(json.dumps({k: v for k, v in manifest.items() if k != "files_refused"}))
    log(f"refused: {len(bad)}")
    return manifest


FIELDS = ["date", "open", "high", "low", "close", "volume", "quote_volume", "trades"]


def write_bars(sym: str, rows: list[dict]) -> None:
    with open(BARS / f"{sym}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)


def load_bars(bars_dir: Path | None = None) -> dict[str, list[dict]]:
    bars_dir = bars_dir or BARS
    out: dict[str, list[dict]] = {}
    for p in sorted(bars_dir.glob("*.csv")):
        with open(p) as f:
            rows = []
            for r in csv.DictReader(f):
                rows.append({k: (r[k] if k == "date" else float(r[k])) for k in FIELDS})
        out[p.stem] = rows
    return out


def fetch_hourly(sym: str, day: str) -> list[dict] | None:
    """1h klines for one UTC day from the archive, checksum-verified and cached under data/raw.

    Returns rows {"hour_utc": "YYYY-MM-DDTHH:00Z", open, high, low, close, quote_volume, trades},
    or None if the day is not published yet (HTTP 404) or failed verification.
    """
    key = f"data/spot/daily/klines/{sym}/1h/{sym}-1h-{day}.zip"
    _, blob, status = _fetch_verified(key)
    if blob is None:
        return None
    rows = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for name in z.namelist():
            for rec in csv.reader(io.TextIOWrapper(z.open(name))):
                if not rec or not rec[0].strip().isdigit():
                    continue
                ts = int(rec[0])
                if ts > 10**14:
                    ts //= 1000
                rows.append({"hour_utc": time.strftime("%Y-%m-%dT%H:00Z", time.gmtime(ts / 1000)),
                             "open": float(rec[1]), "high": float(rec[2]), "low": float(rec[3]),
                             "close": float(rec[4]), "quote_volume": float(rec[7]), "trades": int(rec[8])})
    return rows

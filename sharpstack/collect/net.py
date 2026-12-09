"""Read-only HTTP for the forward collectors (standard library only).

* GET only, except Solana JSON-RPC, which is a POST by protocol. `rpc()` accepts only the
  read methods in READ_ONLY_RPC; any other method (every write or transaction method) raises
  before a socket is opened. There are no credentials anywhere: every endpoint is public.
* A per-host minimum interval keeps each source under its free rate limit.
* Every call returns a record, success or failure, so a failed request is data, not a crash.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

UA = "sharpstack-research/0.2 (read-only market data recorder)"

# Seconds between calls to the same host. Free limits checked 2026-12-06:
#   GeckoTerminal keyless ~5/min (CoinGecko: "IP-based, may vary"); DexScreener tokens/v1 300/min;
#   Solana public RPC 100 req/10 s per IP, 40 per method; CoinGecko keyless ~5/min.
MIN_INTERVAL = {
    "api.geckoterminal.com": 13.0,
    "api.coingecko.com": 13.0,
    "api.dexscreener.com": 0.25,
    "api.mainnet-beta.solana.com": 0.35,
    "api.jup.ag": 2.1,                      # keyless 0.5 req/s (developers.jup.ag rate limits)
}
DEFAULT_INTERVAL = 0.2

READ_ONLY_RPC = frozenset({
    "getAccountInfo", "getMultipleAccounts", "getTokenLargestAccounts", "getTokenSupply",
    "getSlot", "getBlockTime", "getSignaturesForAddress", "getTransaction",
})


class RpcRefused(Exception):
    pass


class Net:
    """The one door to the network. Tests replace `opener` with a fake."""

    def __init__(self, opener=None, clock=time.monotonic, sleep=time.sleep):
        self.opener = opener or _urlopen
        self.clock, self.sleep = clock, sleep
        self._last: dict[str, float] = {}
        self.calls = 0

    def _wait(self, host: str) -> None:
        gap = MIN_INTERVAL.get(host, DEFAULT_INTERVAL)
        last = self._last.get(host)
        if last is not None:
            d = self.clock() - last
            if d < gap:
                self.sleep(gap - d)
        self._last[host] = self.clock()

    def get(self, url: str, headers: dict | None = None) -> dict:
        return self._call(url, None, headers or {})

    def rpc(self, url: str, method: str, params: list) -> dict:
        if method not in READ_ONLY_RPC:
            raise RpcRefused(f"RPC method {method!r} is not in the read-only allowlist")
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        rec = self._call(url, body, {"Content-Type": "application/json"})
        rec["rpc_method"] = method
        return rec

    def _call(self, url: str, body: bytes | None, headers: dict) -> dict:
        host = urlsplit(url).hostname or ""
        self._wait(host)
        self.calls += 1
        rec = {"observed_at": _now(), "url": url, "status": None, "error": None, "sha256": None, "body": None}
        try:
            status, raw = self.opener(url, body, dict(headers, **{"User-Agent": UA, "Accept": headers.get("Accept", "application/json")}))
            rec["status"] = status
            rec["sha256"] = hashlib.sha256(raw).hexdigest()
            rec["body"] = json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            rec["status"], rec["error"] = e.code, f"HTTP {e.code}"
        except Exception as e:  # timeouts, DNS, bad JSON: recorded, never raised
            rec["error"] = f"{type(e).__name__}: {e}"[:300]
        rec["received_at"] = _now()
        return rec


def _urlopen(url: str, body: bytes | None, headers: dict) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers)  # data is set only by Net.rpc
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, r.read()


def _now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"

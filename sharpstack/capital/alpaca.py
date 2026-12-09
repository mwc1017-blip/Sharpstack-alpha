"""Alpaca PAPER broker adapter. Paper only, by construction.

Guards (all tested):
  * The trading host is the constant PAPER_HOST. There is no argument, setting or environment
    variable that changes it. A live adapter would be a separate class in a separate reviewed
    change, requiring Matt's written authorization (docs/PROMOTION_CRITERIA.md, stage 5).
  * Key ids must start with "PK" (Alpaca's paper prefix) and the account number with "PA"
    (paper accounts); otherwise the adapter refuses to run. Alpaca also rejects a paper key on
    the live host (HTTP 401), so a mix-up fails closed twice.
  * Endpoints used: account, positions, orders, fill/fee activities, assets, market data.
    Nothing that moves money: no transfers, no wallets, no bank links, no account configuration.
  * Credentials are read at run time from the macOS keychain or environment variables on the
    machine that runs the job. They are never written to disk, logged, or stored in this repo.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from .broker import Broker, Fill, Order

PAPER_HOST = "https://paper-api.alpaca.markets"
DATA_HOST = "https://data.alpaca.markets"
KEYCHAIN_SERVICE = "sharpstack-alpaca-paper"
ENV_ID, ENV_PASS = "APCA_PAPER_KEY_ID", "APCA_PAPER_SECRET_KEY"
_HDR_ID, _HDR_PASS = "APCA-API-KEY-ID", "APCA-API-SECRET-KEY"
ALLOWED_PATHS = ("/v2/account", "/v2/positions", "/v2/orders", "/v2/account/activities/FILL",
                 "/v2/account/activities/CFEE", "/v2/assets", "/v1beta3/crypto/us/latest/quotes",
                 "/v1beta3/crypto/us/bars")


class NotPaper(RuntimeError):
    pass


@dataclass(frozen=True)
class PaperCredentials:
    key_id: str
    _pass: str

    def __repr__(self) -> str:                      # never print the credential
        return f"PaperCredentials(key_id={self.key_id[:4]}...)"

    @classmethod
    def load(cls) -> "PaperCredentials":
        kid, kp = _keychain("key_id"), _keychain("key")
        if not (kid and kp):
            kid, kp = os.environ.get(ENV_ID), os.environ.get(ENV_PASS)
        if not (kid and kp):
            raise NotPaper(f"no paper credentials: keychain service {KEYCHAIN_SERVICE!r} or env {ENV_ID}/{ENV_PASS}")
        c = cls(kid, kp)
        c.check()
        return c

    def check(self) -> None:
        if not self.key_id.startswith("PK"):
            raise NotPaper("key id does not have Alpaca's paper prefix PK; refusing")


def _keychain(account: str) -> str | None:
    if not shutil.which("security"):
        return None
    r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def urllib_transport(method: str, url: str, body: dict | None, headers: dict) -> tuple[int, object]:
    raw = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=raw, method=method, headers=dict(headers, **{"Content-Type": "application/json"}))
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None


class AlpacaPaperBroker(Broker):
    environment = "paper"

    def __init__(self, creds: PaperCredentials, symbols: list[str], transport=urllib_transport):
        creds.check()
        self._c, self._t = creds, transport
        self.symbols = list(symbols)           # Alpaca crypto pairs, e.g. "BTC/USD"
        self._norm = {s.replace("/", ""): s for s in self.symbols}
        self._order_cid: dict[str, str] = {}
        acct = self._get(PAPER_HOST, "/v2/account")
        if not str(acct.get("account_number", "")).startswith("PA"):
            raise NotPaper("account number is not a paper account (PA...); refusing")
        self.account = acct
        self.assets = {}
        for s in self.symbols:
            a = self._get(PAPER_HOST, "/v2/assets/" + quote(s, safe=""))
            if not a.get("tradable"):
                raise NotPaper(f"{s} is not tradable on this account")
            self.assets[s] = a

    # -- http ---------------------------------------------------------------------------
    def _req(self, method: str, host: str, path: str, params: dict | None = None, body: dict | None = None):
        if host not in (PAPER_HOST, DATA_HOST) or not path.startswith(ALLOWED_PATHS):
            raise NotPaper(f"endpoint not allowed: {host}{path}")
        url = host + path + ("?" + urlencode(params) if params else "")
        status, data = self._t(method, url, body, {_HDR_ID: self._c.key_id, _HDR_PASS: self._c._pass})
        if status >= 400:
            raise RuntimeError(f"Alpaca {method} {path} -> HTTP {status}: {str(data)[:200]}")
        return data

    def _get(self, host, path, params=None):
        return self._req("GET", host, path, params)

    # -- Broker interface ---------------------------------------------------------------
    def cash(self) -> float:
        return float(self._get(PAPER_HOST, "/v2/account")["cash"])

    def positions(self) -> dict[str, float]:
        out = {}
        for p in self._get(PAPER_HOST, "/v2/positions"):
            sym = self._norm.get(p["symbol"], p["symbol"])
            out[sym] = float(p["qty"])
        return out

    def open_orders(self) -> list:
        return self._get(PAPER_HOST, "/v2/orders", {"status": "open"})

    def round_qty(self, sym: str, qty: float) -> float:
        a = self.assets.get(sym, {})
        inc = float(a.get("min_trade_increment") or 1e-9)
        q = math.floor(qty / inc + 1e-9) * inc
        return q if q >= float(a.get("min_order_size") or 0) else 0.0

    def submit(self, order: Order, price: float, cost_bps: float, ts: str):
        qty = self.round_qty(order.symbol, order.qty)
        if qty <= 0:
            return None
        body = {"symbol": order.symbol, "qty": f"{qty:.9f}".rstrip("0").rstrip("."), "side": order.side,
                "type": "market", "time_in_force": "gtc", "client_order_id": order.client_id}
        try:
            r = self._req("POST", PAPER_HOST, "/v2/orders", body=body)
        except RuntimeError as e:
            if "HTTP 422" in str(e) and "client_order_id" in str(e):
                return {"duplicate": order.client_id}      # already submitted: idempotent retry
            raise
        self._order_cid[r["id"]] = order.client_id
        return r

    def _activities(self, kind: str) -> list[dict]:
        out, token = [], None
        while True:
            params = {"direction": "asc", "page_size": 100}
            if token:
                params["page_token"] = token
            page = self._get(PAPER_HOST, f"/v2/account/activities/{kind}", params) or []
            out += page
            if len(page) < 100:
                return out
            token = page[-1]["id"]

    def fills(self) -> list[Fill]:
        acts = self._activities("FILL")
        if any(a["order_id"] not in self._order_cid for a in acts):
            for o in self._get(PAPER_HOST, "/v2/orders", {"status": "all", "limit": 500, "direction": "asc"}):
                self._order_cid[o["id"]] = o.get("client_order_id", o["id"])
        out = []
        for a in acts:
            out.append(Fill(fill_id=a["id"], client_id=self._order_cid.get(a["order_id"], a["order_id"]),
                            symbol=self._norm.get(a["symbol"], a["symbol"]), side=a["side"],
                            qty=float(a["qty"]), price=float(a["price"]), fee=0.0, ts=a["transaction_time"]))
        return out

    def fee_activities(self) -> list[dict]:
        """Crypto fee activities (Alpaca may charge crypto fees in the received asset)."""
        try:
            return self._activities("CFEE")
        except RuntimeError:
            return []

    # -- market data (monitoring and marks) ---------------------------------------------
    def quotes(self) -> dict[str, dict]:
        d = self._get(DATA_HOST, "/v1beta3/crypto/us/latest/quotes", {"symbols": ",".join(self.symbols)})
        return d.get("quotes", {})

    def mids(self) -> dict[str, float]:
        out = {}
        for s, q in self.quotes().items():
            bp, ap = float(q.get("bp") or 0), float(q.get("ap") or 0)
            if bp > 0 and ap > 0:
                out[s] = (bp + ap) / 2
        return out

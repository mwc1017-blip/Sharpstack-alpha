"""Forward collectors for data that cannot be downloaded later.

Each collector takes (net, store, ctx) and returns a list of raw response records. Bodies are
stored verbatim (except very deep order books, which are cut to TOP_LEVELS per side and say so);
features are derived later by research code, so a parsing mistake never loses data.

Survivorship: Solana tokens are tracked from the moment we first see them, whatever happens to
them afterwards. Dead tokens show up as empty DexScreener answers, which are recorded too.
The sample is "pools listed as new or trending at each run time", which is chosen by clock time,
not by outcome. It is not a census of every launch.
"""

from __future__ import annotations

import datetime as dt

from .net import Net
from .store import Store

GT = "https://api.geckoterminal.com/api/v2"
GT_HEADERS = {"Accept": "application/json;version=20230302"}
DEXS = "https://api.dexscreener.com/tokens/v1/solana/"
SOL_RPC = "https://api.mainnet-beta.solana.com"
TOP_LEVELS = 50

TRACK_FULL_HOURS = 48      # every run while younger than this
TRACK_DAYS = 30            # then once a day (the 00 UTC run) until this age
NEW_POOL_PAGES = 1         # 20 pools per page
SAFETY_MAX_PER_RUN = 40
HOLDERS_RESOLVED = 20

BOOK_ASSETS = ("BTC", "ETH", "SOL")


def _book_urls(asset: str) -> dict[str, str]:
    kr = {"BTC": "XBTUSD", "ETH": "ETHUSD", "SOL": "SOLUSD"}[asset]
    return {
        "binance": f"https://data-api.binance.vision/api/v3/depth?symbol={asset}USDT&limit={TOP_LEVELS}",
        "coinbase": f"https://api.exchange.coinbase.com/products/{asset}-USD/book?level=2",
        "kraken": f"https://api.kraken.com/0/public/Depth?pair={kr}&count={TOP_LEVELS}",
        "okx": f"https://www.okx.com/api/v5/market/books?instId={asset}-USDT&sz={TOP_LEVELS}",
    }


RATE_URLS = {
    "kraken_usdt_usd": "https://api.kraken.com/0/public/Ticker?pair=USDTUSD",
    "coinbase_usdt_usd": "https://api.exchange.coinbase.com/products/USDT-USD/ticker",
}


# ---------------------------------------------------------------------------- Solana: discovery
def solana_pools(net: Net, store: Store, ctx: dict) -> list[dict]:
    recs = []
    for page in range(1, NEW_POOL_PAGES + 1):
        r = net.get(f"{GT}/networks/solana/new_pools?page={page}", GT_HEADERS)
        r["list"] = "new_pools"
        recs.append(r)
    r = net.get(f"{GT}/networks/solana/trending_pools?page=1", GT_HEADERS)
    r["list"] = "trending_pools"
    recs.append(r)

    seen = store.first_seen()
    new_rows = []
    for r in recs:
        for pool in parse_gt_pools(r.get("body")):
            mint = pool["base_mint"]
            if mint and mint not in seen:
                row = {"mint": mint, "first_seen": r["observed_at"], "via": r["list"], "pool": pool["pool"],
                       "dex": pool["dex"], "pool_created_at": pool["pool_created_at"], "run_id": ctx["run_id"]}
                seen[mint] = row
                new_rows.append(row)
    store.add_first_seen(new_rows)
    ctx["new_mints"] = [r["mint"] for r in new_rows]
    return recs


def parse_gt_pools(body) -> list[dict]:
    """GeckoTerminal JSON:API pool list -> base mint, pool address, dex. Tolerant of shape drift."""
    out = []
    for d in (body or {}).get("data", []) if isinstance(body, dict) else []:
        a = d.get("attributes", {}) or {}
        rel = d.get("relationships", {}) or {}
        base = ((rel.get("base_token") or {}).get("data") or {}).get("id", "")
        dex = ((rel.get("dex") or {}).get("data") or {}).get("id")
        out.append({"pool": a.get("address"), "base_mint": base.split("_", 1)[1] if "_" in base else None,
                    "dex": dex, "pool_created_at": a.get("pool_created_at")})
    return out


# ---------------------------------------------------------------------------- Solana: tracking
def tracked_now(seen: dict[str, dict], now: dt.datetime) -> list[str]:
    """Mints to price this run: all younger than TRACK_FULL_HOURS; older ones up to TRACK_DAYS
    only on the first run of the UTC day (hour 0 or 1)."""
    daily = now.hour < 2
    out = []
    for mint, r in seen.items():
        age_h = (now - _ts(r["first_seen"])).total_seconds() / 3600
        if age_h < TRACK_FULL_HOURS or (daily and age_h < TRACK_DAYS * 24):
            out.append(mint)
    return sorted(out)


def solana_track(net: Net, store: Store, ctx: dict) -> list[dict]:
    mints = tracked_now(store.first_seen(), ctx["now"])
    recs = []
    for i in range(0, len(mints), 30):
        chunk = mints[i:i + 30]
        r = net.get(DEXS + ",".join(chunk))
        r["mints"] = chunk
        recs.append(r)
    return recs


# ---------------------------------------------------------------------------- Solana: safety
def solana_safety(net: Net, store: Store, ctx: dict) -> list[dict]:
    """At first sight: mint and freeze authority, supply, largest holders and who owns them.
    Read-only RPC methods only."""
    recs = []
    for mint in ctx.get("new_mints", [])[:SAFETY_MAX_PER_RUN]:
        a = net.rpc(SOL_RPC, "getAccountInfo", [mint, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        h = net.rpc(SOL_RPC, "getTokenLargestAccounts", [mint, {"commitment": "confirmed"}])
        for r in (a, h):
            r["mint"] = mint
            recs.append(r)
        accts = [x.get("address") for x in (((h.get("body") or {}).get("result") or {}).get("value") or [])][:HOLDERS_RESOLVED]
        if accts:
            o = net.rpc(SOL_RPC, "getMultipleAccounts", [accts, {"encoding": "jsonParsed", "commitment": "confirmed"}])
            o["mint"] = mint
            recs.append(o)
    return recs


# ---------------------------------------------------------------------------- CEX books
def cex_books(net: Net, store: Store, ctx: dict) -> list[dict]:
    recs = []
    for asset in BOOK_ASSETS:
        for venue, url in _book_urls(asset).items():
            r = net.get(url)
            r["venue"], r["asset"] = venue, asset
            _truncate_book(r)
            recs.append(r)
    for name, url in RATE_URLS.items():
        r = net.get(url)
        r["rate"] = name
        recs.append(r)
    return recs


def _truncate_book(r: dict) -> None:
    b = r.get("body")
    if isinstance(b, dict) and r.get("venue") == "coinbase":
        for side in ("bids", "asks"):
            if isinstance(b.get(side), list) and len(b[side]) > TOP_LEVELS:
                b[side] = b[side][:TOP_LEVELS]
                r["truncated_to"] = TOP_LEVELS


# ---------------------------------------------------------------------------- funding (2nd venue)
def okx_funding(net: Net, store: Store, ctx: dict) -> list[dict]:
    """Binance funding is in its public archive; OKX keeps only ~3 months, so record it now."""
    recs = []
    for asset in BOOK_ASSETS:
        r = net.get(f"https://www.okx.com/api/v5/public/funding-rate?instId={asset}-USDT-SWAP")
        r["asset"] = asset
        recs.append(r)
    return recs


# ---------------------------------------------------------------------------- attention/sentiment
def sentiment(net: Net, store: Store, ctx: dict) -> list[dict]:
    """CoinGecko trending searches (point-in-time attention; data provided by CoinGecko) and the
    Fear & Greed index (full history once a day, to detect revisions)."""
    recs = [dict(net.get("https://api.coingecko.com/api/v3/search/trending"), feed="coingecko_trending")]
    limit = 0 if ctx["now"].hour < 2 else 1
    recs.append(dict(net.get(f"https://api.alternative.me/fng/?limit={limit}"), feed="fear_greed"))
    return recs


COLLECTORS = {
    "solana_pools": solana_pools,      # must run before solana_safety (sets new_mints)
    "solana_safety": solana_safety,
    "solana_track": solana_track,
    "cex_books": cex_books,
    "okx_funding": okx_funding,
    "sentiment": sentiment,
}


def _ts(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))

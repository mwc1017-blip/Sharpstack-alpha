"""Forward collectors for data that cannot be downloaded later.

Each collector takes (net, store, ctx) and returns a list of raw response records. Bodies are
stored verbatim (except very deep order books, which are cut to TOP_LEVELS per side and say so);
features are derived later by research code, so a parsing mistake never loses data.

Sampling: Solana tokens are tracked from the moment we first see them, whatever happens to
them afterwards (no post-sighting exclusion; this is not a survivorship-free census). Dead tokens show up as empty DexScreener answers, which are recorded too.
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
NEW_POOL_PAGES = 3         # 20 pools per page; 3 pages = 39 s at GeckoTerminal's keyless pace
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
                       "dex": pool["dex"], "pool_created_at": pool["pool_created_at"], "run_id": ctx["run_id"],
                       "reserve_usd_at_first_sight": pool["reserve_usd"]}
                seen[mint] = row
                new_rows.append(row)
    store.add_first_seen(new_rows)
    ctx["new_mints"] = [r["mint"] for r in new_rows]
    cov = launch_coverage([p for r in recs if r["list"] == "new_pools" for p in parse_gt_pools(r.get("body"))],
                          ctx.get("expected_every_hours", 2.0))
    cov.update(observed_at=recs[0]["observed_at"] if recs else None, new_first_seen=len(new_rows))
    store.append_state("coverage.jsonl", [cov])
    return recs


def launch_coverage(pools: list[dict], interval_h: float) -> dict:
    """How much of the launch flow one run sees. The new-pools list is newest first: if its n pools
    span s seconds of creation time, pools appear at about n/s per second, and a run every
    interval_h hours sees n of roughly n/s * interval_h * 3600 pools created in between."""
    ts = sorted(_ts(p["pool_created_at"]).timestamp() for p in pools if p.get("pool_created_at"))
    if len(ts) < 2 or ts[-1] <= ts[0]:
        return {"pools": len(ts), "span_s": None, "est_pools_per_hour": None, "est_coverage": None}
    span = ts[-1] - ts[0]
    rate_h = (len(ts) - 1) / span * 3600
    return {"pools": len(ts), "span_s": round(span, 1), "est_pools_per_hour": round(rate_h, 1),
            "est_coverage": round(min(1.0, len(ts) / (rate_h * interval_h)), 5)}


def parse_gt_pools(body) -> list[dict]:
    """GeckoTerminal JSON:API pool list -> base mint, pool address, dex. Tolerant of shape drift."""
    out = []
    for d in (body or {}).get("data", []) if isinstance(body, dict) else []:
        a = d.get("attributes", {}) or {}
        rel = d.get("relationships", {}) or {}
        base = ((rel.get("base_token") or {}).get("data") or {}).get("id", "")
        dex = ((rel.get("dex") or {}).get("data") or {}).get("id")
        out.append({"pool": a.get("address"), "base_mint": base.split("_", 1)[1] if "_" in base else None,
                    "dex": dex, "pool_created_at": a.get("pool_created_at"),
                    "reserve_usd": _f(a.get("reserve_in_usd"))})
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
        ctx.setdefault("decimals", {})[mint] = _parsed(a).get("decimals")
        if accts:
            o = net.rpc(SOL_RPC, "getMultipleAccounts", [accts, {"encoding": "jsonParsed", "commitment": "confirmed"}])
            o["mint"] = mint
            recs.append(o)
            owners = []
            for acc in (((o.get("body") or {}).get("result") or {}).get("value") or []):
                ow = _parsed({"body": {"result": {"value": acc}}}).get("owner")
                if ow and ow not in owners:
                    owners.append(ow)
            ctx.setdefault("holders", {})[mint] = owners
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


# ---------------------------------------------------------------------------- Solana: executable quotes (E4 shadow)
SHADOW_USD = 100
SHADOW_MIN_RESERVE_USD = 10_000
SHADOW_MAX_ENTRIES = 15
SHADOW_MAX_EXITS = 20
SHADOW_HORIZONS_H = (24, 168)


def jupiter_shadow(net: Net, store: Store, ctx: dict) -> list[dict]:
    """Forward record of EXECUTABLE round trips for E4. No token is dropped after first sight;
    the population is "tokens visible in GeckoTerminal's lists at run time", not all launches.

    Entry: a $100 USDC->token Jupiter quote at first sight, for every new token whose pool had
    at least $10k liquidity (no other screen: E4's screens are applied in analysis, so no
    selection happens here). Exits: token->USDC quotes for the quoted amount at 24 h and 7 d.
    A token with no route at exit is recorded as such (analysis treats it as a total loss).
    Quote only: no taker, so Jupiter returns no transaction. Nothing is ever signed or sent."""
    from ..venues.pricing import USDC, JUP
    recs = []
    seen = store.first_seen()
    entries = store.read_state("e4_entries.jsonl")
    entered = {e["mint"] for e in entries}
    cands = [m for m in ctx.get("new_mints", []) if m not in entered
             and (seen.get(m, {}).get("reserve_usd_at_first_sight") or 0) >= SHADOW_MIN_RESERVE_USD]
    new_entries = []
    for m in cands[:SHADOW_MAX_ENTRIES]:
        r = net.get(f"{JUP}/swap/v2/order?inputMint={USDC}&outputMint={m}&amount={SHADOW_USD * 10**6}&slippageBps=100")
        r.update(kind="entry", mint=m, usd=SHADOW_USD)
        recs.append(r)
        b = r.get("body") or {}
        new_entries.append({"mint": m, "at": r["observed_at"], "usd": SHADOW_USD, "out_raw": b.get("outAmount"),
                            "price_impact": b.get("priceImpact"), "price_impact_pct": b.get("priceImpactPct"),
                            "out_usd": b.get("outUsdValue"), "router": b.get("router"),
                            "error": b.get("errorMessage") or b.get("error") or r.get("error"),
                            "ok": bool(b.get("outAmount")) and not r.get("error")})
    store.append_state("e4_entries.jsonl", new_entries)

    done = {(x["mint"], x["horizon_h"]) for x in store.read_state("e4_exits.jsonl")}
    due = []
    for e in entries:
        if not e.get("ok"):
            continue
        age_h = (ctx["now"] - _ts(e["at"])).total_seconds() / 3600
        for h in SHADOW_HORIZONS_H:
            if age_h >= h and (e["mint"], h) not in done:
                due.append((e, h))
    exits = []
    for e, h in sorted(due, key=lambda x: x[0]["at"])[:SHADOW_MAX_EXITS]:
        r = net.get(f"{JUP}/swap/v2/order?inputMint={e['mint']}&outputMint={USDC}&amount={e['out_raw']}&slippageBps=100")
        r.update(kind="exit", mint=e["mint"], horizon_h=h)
        recs.append(r)
        b = r.get("body") or {}
        exits.append({"mint": e["mint"], "horizon_h": h, "at": r["observed_at"], "usd_out_raw": b.get("outAmount"),
                      "price_impact_pct": b.get("priceImpactPct"),
                      "ok": bool(b.get("outAmount")) and not r.get("error"),
                      "error": b.get("errorMessage") or r.get("error")})
    store.append_state("e4_exits.jsonl", exits)
    return recs


def e4_outcomes(first_seen: dict, entries: list[dict], exits: list[dict], now, horizons=SHADOW_HORIZONS_H) -> dict:
    """Every first-seen token gets exactly one outcome per horizon; nothing is excluded.
    below_reserve: under the $10k entry floor (kept, with its reserve) | entry_no_quote: Jupiter
    could not route $100 in | pending: horizon not reached | exit_backlog: due but not yet quoted |
    exit_no_route: no route out = total loss | exit_ok: quoted, with gross USD return."""
    ent = {e["mint"]: e for e in entries}
    ex = {(x["mint"], x["horizon_h"]): x for x in exits}
    out = {h: {"below_reserve": 0, "not_entered_cap": 0, "entry_no_quote": 0, "pending": 0, "exit_backlog": 0,
               "exit_no_route": 0, "exit_ok": 0, "returns": []} for h in horizons}
    for m, row in first_seen.items():
        e = ent.get(m)
        for h in horizons:
            o = out[h]
            if e is None:
                k = "below_reserve" if (row.get("reserve_usd_at_first_sight") or 0) < SHADOW_MIN_RESERVE_USD else "not_entered_cap"
                o[k] += 1
            elif not e.get("ok"):
                o["entry_no_quote"] += 1
            elif (now - _ts(e["at"])).total_seconds() < h * 3600:
                o["pending"] += 1
            elif (m, h) not in ex:
                o["exit_backlog"] += 1
            elif not ex[(m, h)].get("ok"):
                o["exit_no_route"] += 1
                o["returns"].append(-1.0)
            else:
                o["exit_ok"] += 1
                o["returns"].append(int(ex[(m, h)]["usd_out_raw"]) / 1e6 / e["usd"] - 1)
    return out


# ---------------------------------------------------------------------------- Solana: wallet activity
WALLET_TOKENS_PER_RUN = 10
WALLET_TOP_OWNERS = 5
WALLET_SIGS = 20


def solana_wallets(net: Net, store: Store, ctx: dict) -> list[dict]:
    """Wallet activity around new tokens, read-only and public:
    the creator (fee payer of the mint's oldest transaction, when it is within the last 1,000)
    and the top-5 holder owners: their latest signatures at first sight, again after 24 h.
    Analysis looks for creator/insider selling and holder churn; labels are never bought or
    inferred after the fact."""
    recs = []
    watch_new = []
    for m in ctx.get("new_mints", [])[:WALLET_TOKENS_PER_RUN]:
        owners = ctx.get("holders", {}).get(m, [])[:WALLET_TOP_OWNERS]
        s = net.rpc(SOL_RPC, "getSignaturesForAddress", [m, {"limit": 1000, "commitment": "confirmed"}])
        s.update(mint=m, role="mint_history")
        recs.append(s)
        sigs = (s.get("body") or {}).get("result") or []
        creator = None
        if sigs and len(sigs) < 1000:
            t = net.rpc(SOL_RPC, "getTransaction", [sigs[-1]["signature"], {"encoding": "jsonParsed",
                        "maxSupportedTransactionVersion": 0, "commitment": "confirmed"}])
            t.update(mint=m, role="creation_tx")
            recs.append(t)
            keys = (((((t.get("body") or {}).get("result") or {}).get("transaction") or {}).get("message") or {}).get("accountKeys") or [])
            if keys:
                creator = keys[0].get("pubkey") if isinstance(keys[0], dict) else keys[0]
        wallets = ([creator] if creator else []) + [o for o in owners if o != creator]
        for w in wallets:
            r = net.rpc(SOL_RPC, "getSignaturesForAddress", [w, {"limit": WALLET_SIGS, "commitment": "confirmed"}])
            r.update(mint=m, wallet=w, role="creator" if w == creator else "holder", phase="first_sight")
            recs.append(r)
        watch_new.append({"mint": m, "at": ctx["run_id"], "creator": creator, "wallets": wallets})
    store.append_state("wallet_watch.jsonl", watch_new)

    followed = {x["mint"] for x in store.read_state("wallet_followups.jsonl")}
    due = [w for w in store.read_state("wallet_watch.jsonl") if w["mint"] not in followed
           and (ctx["now"] - _ts(w["at"])).total_seconds() >= 24 * 3600][:WALLET_TOKENS_PER_RUN]
    done = []
    for w in due:
        for wal in w["wallets"]:
            r = net.rpc(SOL_RPC, "getSignaturesForAddress", [wal, {"limit": WALLET_SIGS, "commitment": "confirmed"}])
            r.update(mint=w["mint"], wallet=wal, role="creator" if wal == w["creator"] else "holder", phase="24h")
            recs.append(r)
        done.append({"mint": w["mint"], "at": ctx["run_id"]})
    store.append_state("wallet_followups.jsonl", done)
    return recs


# ---------------------------------------------------------------------------- venue coverage
def venue_coverage(net: Net, store: Store, ctx: dict) -> list[dict]:
    """Once a day: which instruments each keyless venue lists (coverage map for the screen)."""
    if ctx["now"].hour >= 2:
        return []
    return [dict(net.get("https://api.exchange.coinbase.com/products"), venue="coinbase"),
            dict(net.get("https://api.kraken.com/0/public/AssetPairs"), venue="kraken"),
            dict(net.get("https://api.jup.ag/tokens/v2/recent"), venue="jupiter_recent")]


COLLECTORS = {
    "solana_pools": solana_pools,      # must run before solana_safety (sets new_mints)
    "solana_safety": solana_safety,
    "solana_track": solana_track,
    "jupiter_shadow": jupiter_shadow,  # after solana_pools (new_mints, reserves)
    "solana_wallets": solana_wallets,  # after solana_safety (holders)
    "venue_coverage": venue_coverage,
    "cex_books": cex_books,
    "okx_funding": okx_funding,
    "sentiment": sentiment,
}


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _parsed(r: dict) -> dict:
    v = ((r.get("body") or {}).get("result") or {}).get("value") or {}
    return (((v.get("data") or {}) if isinstance(v, dict) else {}).get("parsed") or {}).get("info") or {}


def _ts(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))

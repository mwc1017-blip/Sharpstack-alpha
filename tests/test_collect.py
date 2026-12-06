"""Phase 2 collectors, offline: a fake network returns fixture bodies shaped like the public APIs."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from sharpstack.collect import run
from sharpstack.collect.net import Net, RpcRefused
from sharpstack.collect.sources import parse_gt_pools, tracked_now
from sharpstack.collect.store import Store, read_records
from sharpstack.ledger import verify

MINT_A = "A" * 43
MINT_B = "B" * 43


def gt_body(mints):
    return {"data": [{"id": f"solana_P{m[:5]}", "type": "pool",
                      "attributes": {"address": "P" + m[:10], "pool_created_at": "2026-12-06T03:00:00Z"},
                      "relationships": {"base_token": {"data": {"id": f"solana_{m}", "type": "token"}},
                                        "dex": {"data": {"id": "pumpswap", "type": "dex"}}}} for m in mints]}


class FakeOpener:
    def __init__(self, fail_hosts=()):
        self.seen, self.fail_hosts = [], set(fail_hosts)

    def __call__(self, url, body, headers):
        self.seen.append((url, body))
        if any(h in url for h in self.fail_hosts):
            raise TimeoutError("simulated")
        if "new_pools" in url:
            return 200, json.dumps(gt_body([MINT_A])).encode()
        if "trending_pools" in url:
            return 200, json.dumps(gt_body([MINT_A, MINT_B])).encode()
        if body:
            m = json.loads(body)["method"]
            if m == "getTokenLargestAccounts":
                return 200, json.dumps({"result": {"value": [{"address": "H1", "uiAmount": 5.0}]}}).encode()
            return 200, json.dumps({"result": {"value": None}}).encode()
        if "coinbase.com/products/BTC-USD/book" in url:
            return 200, json.dumps({"bids": [["1", "1", 1]] * 500, "asks": [["2", "1", 1]] * 500}).encode()
        return 200, b"{}"


def fake_net(opener):
    return Net(opener=opener, clock=lambda: 0.0, sleep=lambda s: None)


class TestCollect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_rpc_refuses_write_methods_before_any_network(self):
        op = FakeOpener()
        net = fake_net(op)
        for m in ("sendTransaction", "requestAirdrop", "simulateTransaction"):
            with self.assertRaises(RpcRefused):
                net.rpc("https://api.mainnet-beta.solana.com", m, [])
        self.assertEqual(op.seen, [])

    def test_parse_geckoterminal(self):
        p = parse_gt_pools(gt_body([MINT_A]))
        self.assertEqual(p[0]["base_mint"], MINT_A)
        self.assertEqual(p[0]["dex"], "pumpswap")
        self.assertEqual(parse_gt_pools(None), [])
        self.assertEqual(parse_gt_pools({"errors": [1]}), [])

    def test_full_run_records_first_seen_once_and_chains_ledger(self):
        store = Store(self.root)
        now = dt.datetime(2026, 12, 6, 4, 0, tzinfo=dt.timezone.utc)
        s1 = run(store=store, net=fake_net(FakeOpener()), now=now)
        self.assertEqual(sorted(store.first_seen()), [MINT_A, MINT_B])
        self.assertEqual(s1["sources"]["solana_safety"]["records"], 6)   # 2 mints x (info, holders, owners)
        run(store=store, net=fake_net(FakeOpener()), now=now + dt.timedelta(hours=2))
        self.assertEqual(len(store._seen_path.read_text().splitlines()), 2)  # no duplicates
        self.assertTrue(verify(self.root / "ledger" / "collect.jsonl")["ok"])
        books = read_records(self.root / s1["sources"]["cex_books"]["file"])
        cb = next(r for r in books if r.get("venue") == "coinbase" and r.get("asset") == "BTC")
        self.assertEqual(len(cb["body"]["bids"]), 50)
        self.assertEqual(cb["truncated_to"], 50)

    def test_failures_are_recorded_not_raised(self):
        store = Store(self.root)
        s = run(store=store, net=fake_net(FakeOpener(fail_hosts=["okx.com", "dexscreener"])),
                now=dt.datetime(2026, 12, 6, 4, tzinfo=dt.timezone.utc))
        self.assertEqual(s["sources"]["okx_funding"]["errors"], 3)
        recs = read_records(self.root / s["sources"]["okx_funding"]["file"])
        self.assertTrue(all(r["error"].startswith("TimeoutError") for r in recs))

    def test_gap_is_recorded(self):
        store = Store(self.root)
        t0 = dt.datetime(2026, 12, 6, 0, tzinfo=dt.timezone.utc)
        run(only=["sentiment"], store=store, net=fake_net(FakeOpener()), now=t0)
        run(only=["sentiment"], store=store, net=fake_net(FakeOpener()), now=t0 + dt.timedelta(hours=7))
        gaps = [r for r in store.ledger.records() if r["kind"] == "collect_gap"]
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["payload"]["hours"], 7.0)

    def test_recorded_files_are_never_overwritten(self):
        store = Store(self.root)
        store.write("x", "2026-12-06T00:00:00Z", [{"a": 1}])
        store.write("x", "2026-12-06T00:00:00Z", [{"a": 1}])       # identical: fine (idempotent retry)
        with self.assertRaises(FileExistsError):
            store.write("x", "2026-12-06T00:00:00Z", [{"a": 2}])

    def test_tracking_schedule(self):
        now = dt.datetime(2026, 12, 20, 4, tzinfo=dt.timezone.utc)
        seen = {"young": {"first_seen": "2026-12-19T10:00:00.000Z"},
                "old": {"first_seen": "2026-12-10T10:00:00.000Z"},
                "expired": {"first_seen": "2026-11-01T10:00:00.000Z"}}
        self.assertEqual(tracked_now(seen, now), ["young"])
        self.assertEqual(tracked_now(seen, now.replace(hour=0)), ["old", "young"])


if __name__ == "__main__":
    unittest.main()

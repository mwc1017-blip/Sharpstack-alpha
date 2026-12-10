"""Static safety checks: no credentials, no order/signing code, no network writes, no secrets
in workflows. These run on every CI run and every paper step."""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE = [p for d in ("sharpstack", "scripts") for p in (ROOT / d).rglob("*.py")]

FORBIDDEN_CODE = {
    r"\bapi[_-]?key\b": "API key handling",
    r"\bsecret\b": "secret handling",
    r"private[_ ]?key|seed[_ ]?phrase|mnemonic|keypair": "wallet key material",
    # Signing anything (requests or transactions). Reading public transaction signatures
    # (getSignaturesForAddress) is allowed; creating one is not.
    r"\bhmac\b|\bsign\(|\.sign\b|signTransaction|sign_transaction|partialSign|signMessage|sign_message": "signing",
    r"/api/v\d/order|/fapi/|/sapi/|createOrder|place_order|submit_order": "exchange order endpoints",
    r"solders|\bfrom solana\b|\bimport solana\b|solana\.(rpc|transaction|keypair)|web3|eth_account|ccxt|alpaca_trade_api|alpaca\.trading": "trading/wallet SDKs",
    r"sendTransaction|sendRawTransaction|simulateTransaction|requestAirdrop|/swap(?!/v1/quote|/v2/order)\b|swapTransaction|/ultra/v1/(order|execute)|/execute\b|[?&]taker=": "transaction or swap calls",
    r"method=[\"'](POST|PUT|DELETE)|requests\.(post|put|delete)|data=": "network writes",
}
ALLOWED_HOSTS = {"data.binance.vision", "api.github.com", "s3-ap-northeast-1.amazonaws.com",
                 # Alpaca PAPER trading host and its market-data host (Matt, 2026-12-08). The live
                 # trading host is never allowed; see test_no_live_broker_host.
                 "paper-api.alpaca.markets", "data.alpaca.markets",
                 # Phase 2 read-only collectors (public market data, no keys)
                 "data-api.binance.vision", "api.geckoterminal.com", "api.dexscreener.com",
                 "api.mainnet-beta.solana.com", "api.exchange.coinbase.com", "api.kraken.com",
                 "www.okx.com", "api.coingecko.com", "api.alternative.me",
                 # Jupiter: keyless QUOTES only (/swap/v2/order without a taker returns no transaction)
                 "api.jup.ag"}
# (file, matched text) pairs allowed despite FORBIDDEN_CODE, each for a stated reason.
EXEMPT = {
    # Alpaca paper adapter: the two auth header names and the JSON body of a paper order.
    ("sharpstack/capital/alpaca.py", "API-KEY"), ("sharpstack/capital/alpaca.py", "SECRET"),
    ("sharpstack/capital/alpaca.py", "data="),
    # The single collector request body: Solana JSON-RPC reads, behind a read-only allowlist.
    ("sharpstack/collect/net.py", "data="),
}
SECRET_PATTERNS = [
    r"AKIA[0-9A-Z]{16}", r"ghp_[A-Za-z0-9]{36}", r"github_pat_[A-Za-z0-9_]{40,}", r"sk-[A-Za-z0-9]{20,}",
    r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----", r"xox[baprs]-[A-Za-z0-9-]{10,}",
    r"\b[1-9A-HJ-NP-Za-km-z]{87,88}\b",  # base58 Solana secret key length
]


class TestNoLiveTrading(unittest.TestCase):
    def test_no_forbidden_code(self):
        hits = []
        for p in CODE:
            if p.name == "test_safety.py":
                continue
            text = p.read_text()
            for pat, what in FORBIDDEN_CODE.items():
                for m in re.finditer(pat, text, re.IGNORECASE):
                    if (p.relative_to(ROOT).as_posix(), m.group(0)) in EXEMPT:
                        continue
                    line = text[: m.start()].count("\n") + 1
                    hits.append(f"{p.relative_to(ROOT)}:{line} {what}: {m.group(0)!r}")
        self.assertEqual(hits, [])

    def test_no_live_broker_host(self):
        for p in CODE:
            text = p.read_text()
            self.assertIsNone(re.search(r"(?<!paper-)api\.alpaca\.markets", text), p)
            self.assertNotIn("api.coinbase.com/api/v3/brokerage/orders", text, p)

    def test_rpc_allowlist_is_read_only(self):
        from sharpstack.collect.net import READ_ONLY_RPC
        self.assertTrue(all(m.startswith("get") for m in READ_ONLY_RPC), READ_ONLY_RPC)

    def test_only_known_data_hosts(self):
        hosts = set()
        for p in CODE:
            hosts |= set(re.findall(r"https?://([A-Za-z0-9.-]+)", p.read_text()))
        self.assertTrue(hosts <= ALLOWED_HOSTS, hosts - ALLOWED_HOSTS)

    def test_no_secrets_in_tracked_files(self):
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        hits = []
        for f in files:
            p = ROOT / f
            if not p.is_file() or p.suffix in (".png", ".jpg", ".zip"):
                continue
            text = p.read_text(errors="ignore")
            for pat in SECRET_PATTERNS:
                if re.search(pat, text):
                    hits.append(f"{f}: {pat}")
        self.assertEqual(hits, [])

    def test_workflows_use_no_secrets(self):
        """Only broker-paper.yml may reference secrets, only the two Alpaca PAPER key names, and only
        through a GitHub Environment (which Matt restricts to main)."""
        for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
            text = wf.read_text()
            if wf.name == "broker-paper.yml":
                self.assertEqual(set(re.findall(r"secrets\.([A-Z_]+)", text)), {"APCA_PAPER_KEY_ID", "APCA_PAPER_SECRET_KEY"})
                self.assertIn("environment: alpaca-paper", text)
                self.assertNotRegex(text, r"(?<!paper-)api\.alpaca\.markets")
                continue
            if wf.name == "research-loop.yml":
                # Two-repo separation: one read-only token for the research repo, only in the job that
                # runs nothing from it, behind an environment Matt restricts to main.
                self.assertEqual(set(re.findall(r"secrets\.([A-Z_]+)", text)), {"RESEARCH_REPO_TOKEN"})
                fetch = text.split("fetch-research:", 1)[1].split("\n  loop:", 1)[0]
                loop = text.split("\n  loop:", 1)[1].split("\n  publish-research:", 1)[0]
                publish = text.split("\n  publish-research:", 1)[1]
                self.assertNotIn("secrets.", loop)          # untrusted code runs only in this job
                for job in (fetch, publish):
                    self.assertIn("secrets.RESEARCH_REPO_TOKEN", job)
                    self.assertIn("environment: research-repo", job)
                    self.assertNotIn("python", job)         # nothing is executed where the token is
                    self.assertIn("sharpstack-research.git", job)
                continue
            self.assertNotIn("secrets.", text, wf.name)
            self.assertNotRegex(text, r"permissions:[\s\S]*(id-token|packages|deployments):\s*write", wf.name)


if __name__ == "__main__":
    unittest.main()


class SchedulesDisabled(unittest.TestCase):
    def test_no_active_schedule(self):
        """Matt, 2026-12-08: every schedule stays disabled until he activates it in its own commit."""
        import re
        for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
            live = [l for l in wf.read_text().splitlines() if not l.lstrip().startswith("#")]
            self.assertFalse(any(re.match(r"\s*schedule:", l) for l in live), wf.name)

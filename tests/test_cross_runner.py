"""Two GitHub runners = two separate clones of the repo. A file lock cannot coordinate them;
scripts/push_ledger.sh must. Simulated with a local bare origin and two clones."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sh(cwd, *cmd, env=None, check=True):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=check)


@unittest.skipUnless(shutil.which("git"), "git required")
class CrossRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t", PYTHONPATH=str(ROOT))
        origin = self.tmp / "origin.git"
        sh(self.tmp, "git", "init", "-q", "--bare", "-b", "main", str(origin))
        seed = self.tmp / "seed"
        sh(self.tmp, "git", "clone", "-q", str(origin), str(seed))
        (seed / "ledger").mkdir()
        (seed / "scripts").mkdir()
        shutil.copy(ROOT / "scripts/push_ledger.sh", seed / "scripts/push_ledger.sh")
        self._append(seed, "genesis")
        sh(seed, "git", "add", "-A", env=self.env)
        sh(seed, "git", "commit", "-qm", "seed", env=self.env)
        sh(seed, "git", "push", "-q", "origin", "HEAD:main", env=self.env)
        self.a, self.b = self.tmp / "runnerA", self.tmp / "runnerB"
        for c in (self.a, self.b):
            sh(self.tmp, "git", "clone", "-q", str(origin), str(c))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _append(self, repo, text):
        code = (f"from sharpstack.ledger import Ledger; from pathlib import Path; "
                f"Ledger(Path('{repo}/ledger/research.jsonl')).append('note', {{'text': '{text}'}})")
        sh(repo, "python3", "-c", code, env=dict(os.environ, PYTHONPATH=str(ROOT)))

    def _push(self, repo):
        return sh(repo, "sh", "scripts/push_ledger.sh", "main", "ledger", env=dict(self.env, MSG="run"), check=False)

    def test_second_runner_is_refused_and_origin_chain_stays_valid(self):
        self._append(self.a, "runner A")
        self._append(self.b, "runner B")          # both started from the same head
        self.assertEqual(self._push(self.a).returncode, 0)
        r = self._push(self.b)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        check = self.tmp / "check"
        sh(self.tmp, "git", "clone", "-q", str(self.tmp / "origin.git"), str(check))
        from sharpstack.ledger import verify
        v = verify(check / "ledger/research.jsonl")
        self.assertTrue(v["ok"], v)
        self.assertEqual(v["records"], 2)          # genesis + runner A; runner B's line never landed


if __name__ == "__main__":
    unittest.main()

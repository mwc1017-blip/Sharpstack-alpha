# Ledger audit artifacts

`research-2026-12-08-interleaved.jsonl` is `ledger/research.jsonl` exactly as committed in
3f30cf5..aa80da9 on the unmerged branch `claude/e1-funding`. Two `python -m sharpstack research`
processes (started 16:53:46Z and 16:53:57Z) appended to it at once, so from line 409 the hash
chain forks and `verify` reports a seq gap at line 411.

Findings (scripts in the commit that adds this file):
- Lines 1-408 are identical to the repaired ledger.
- Lines 409-584 are two copies of run 53f81c36148fe8f4 (88 records each). Every record's kind
  and payload appears exactly twice and matches the single-writer rerun.
- Line 585 is a `loop_run` record appended later.

Repair (Matt's decision, 2026-12-08T17:06Z): the live ledger keeps lines 1-408; the run was
repeated once with a single writer and produced a byte-identical `reports/research.json`
(sha256 8cc00e10...2085). The two interleaved copies cannot be reduced to one valid chain by
deleting lines, because each line's `prev` hash points at a line of the other writer.
`Ledger.append` now takes an exclusive file lock. This file is never edited.

# Capital approvals

Only Matt adds files here, by merging a PR. Agents never write to this folder.

A limits approval is a JSON file:

```json
{"environment": "paper", "limits_sha256": "<sha256 of config/capital/limits.json>",
 "approved_by": "Matt", "approved_at": "YYYY-MM-DDTHH:MM:SSZ", "note": "why"}
```

A resume after a halt names the halt's ledger sequence:

```json
{"resume_halt_seq": 123, "approved_by": "Matt", "approved_at": "...", "note": "cause found and fixed"}
```

The code has no live environment. An approval with `"environment": "live"` is refused.

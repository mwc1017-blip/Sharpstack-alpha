"""Hard capital limits and their human authorization.

`config/capital/limits.json` holds the limits. They take effect only if a file in
`approvals/capital/` names the SHA-256 of that exact limits file and the environment it is
approved for. Agents never write approval files (CLAUDE.md); Matt adds one by merging a PR.
Changing any number in limits.json changes its hash, so the old approval no longer matches and
the account refuses to start until a new approval is merged.

The only environment this code can run is "paper". "live" is a recognised name so that an
approval for it can be refused explicitly.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
LIMITS_PATH = ROOT / "config" / "capital" / "limits.json"
APPROVALS = ROOT / "approvals" / "capital"
ENVIRONMENTS = ("paper", "live")


class LimitsNotApproved(RuntimeError):
    pass


class LiveExecutionDisabled(RuntimeError):
    pass


@dataclass(frozen=True)
class Limits:
    version: int
    environment: str
    max_account_equity_usd: float      # equity above this is never put at risk (excess stays idle)
    max_gross_exposure_frac: float     # sum of |position| / equity
    max_position_frac: float           # any one symbol / equity
    max_order_notional_usd: float      # any one order
    max_daily_turnover_frac: float     # traded notional per UTC day / equity
    max_daily_loss_frac: float         # halt when equity falls this far from the day's start
    max_drawdown_frac: float           # halt when equity falls this far from its peak
    max_orders_per_day: int
    allowed_symbols: tuple[str, ...]   # empty = any symbol the strategy's universe allows
    reconcile_tolerance_usd: float
    long_only: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> "Limits":
        d = {k: v for k, v in d.items() if not k.startswith("_")}
        d["allowed_symbols"] = tuple(d.get("allowed_symbols", ()))
        lim = cls(**d)
        lim.validate()
        return lim

    def validate(self) -> None:
        if self.environment not in ENVIRONMENTS:
            raise ValueError(f"unknown environment {self.environment!r}")
        for name in ("max_gross_exposure_frac", "max_position_frac", "max_daily_loss_frac", "max_drawdown_frac"):
            v = getattr(self, name)
            if not 0 < v <= 1:
                raise ValueError(f"{name} must be in (0, 1]: {v}")
        if self.max_gross_exposure_frac > 1:
            raise ValueError("leverage is not allowed")
        if not self.long_only:
            raise ValueError("short selling is not allowed")
        if min(self.max_account_equity_usd, self.max_order_notional_usd, self.max_daily_turnover_frac,
               self.max_orders_per_day, self.reconcile_tolerance_usd) <= 0:
            raise ValueError("limits must be positive")


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_approved(limits_path: Path = LIMITS_PATH, approvals: Path = APPROVALS) -> tuple[Limits, dict]:
    """Return the limits and the approval that covers them, or raise."""
    lim = Limits.from_dict(json.loads(Path(limits_path).read_text()))
    if lim.environment != "paper":
        raise LiveExecutionDisabled("only the paper environment exists in this codebase")
    digest = file_sha256(limits_path)
    for f in sorted(Path(approvals).glob("*.json")):
        a = json.loads(f.read_text())
        if a.get("limits_sha256") == digest and a.get("environment") == lim.environment:
            if not a.get("approved_by") or not a.get("approved_at"):
                continue
            return lim, dict(a, file=f.name)
    raise LimitsNotApproved(f"no approval in {approvals} for limits sha256 {digest} ({lim.environment})")

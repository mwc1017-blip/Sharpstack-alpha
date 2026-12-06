"""Performance statistics. Daily returns, 365-day year (crypto trades every day)."""

from __future__ import annotations

import math
import random
from statistics import NormalDist

N = NormalDist()
YEAR = 365


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def stdev(xs):
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def sharpe(rets, annualize=True):
    s = stdev(rets)
    if s == 0:
        return 0.0
    sr = mean(rets) / s
    return sr * math.sqrt(YEAR) if annualize else sr


def cagr(rets):
    if not rets:
        return 0.0
    g = 1.0
    for r in rets:
        g *= 1 + r
    return g ** (YEAR / len(rets)) - 1 if g > 0 else -1.0


def total_return(rets):
    g = 1.0
    for r in rets:
        g *= 1 + r
    return g - 1


def max_drawdown(rets):
    peak, eq, mdd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        mdd = max(mdd, 1 - eq / peak)
    return mdd


def skew_kurt(rets):
    m, s = mean(rets), stdev(rets)
    if s == 0 or len(rets) < 4:
        return 0.0, 3.0
    n = len(rets)
    sk = sum(((x - m) / s) ** 3 for x in rets) / n
    ku = sum(((x - m) / s) ** 4 for x in rets) / n
    return sk, ku


def psr(rets, sr_benchmark=0.0):
    """Probabilistic Sharpe ratio (Bailey & Lopez de Prado 2012), per-period SR."""
    n = len(rets)
    if n < 10:
        return 0.0
    sr = sharpe(rets, annualize=False)
    sk, ku = skew_kurt(rets)
    denom = math.sqrt(max(1e-12, 1 - sk * sr + (ku - 1) / 4 * sr * sr))
    return N.cdf((sr - sr_benchmark) * math.sqrt(n - 1) / denom)


def expected_max_sr(trial_srs):
    """Expected maximum per-period SR under the null across len(trial_srs) trials."""
    n = len(trial_srs)
    if n < 2:
        return 0.0
    v = stdev(trial_srs)
    g = 0.5772156649
    return v * ((1 - g) * N.inv_cdf(1 - 1 / n) + g * N.inv_cdf(1 - 1 / (n * math.e)))


def dsr(rets, trial_srs):
    """Deflated Sharpe ratio: PSR against the expected max SR of all trials."""
    return psr(rets, expected_max_sr(trial_srs))


def block_bootstrap_sharpe_ci(rets, block=20, n_boot=1000, seed=7, alpha=0.05):
    """Stationary-ish moving block bootstrap CI for the annualized Sharpe."""
    if len(rets) < block * 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(rets)
    out = []
    for _ in range(n_boot):
        sample = []
        while len(sample) < n:
            j = rng.randrange(0, n - block)
            sample.extend(rets[j:j + block])
        out.append(sharpe(sample[:n]))
    out.sort()
    return out[int(alpha / 2 * n_boot)], out[int((1 - alpha / 2) * n_boot) - 1]


def paired_excess_pvalue(a, b, block=20, n_boot=1000, seed=11):
    """One-sided p-value that mean(a - b) <= 0, by block bootstrap of the daily differences."""
    d = [x - y for x, y in zip(a, b)]
    if len(d) < block * 2:
        return float("nan")
    m = mean(d)
    centred = [x - m for x in d]
    rng = random.Random(seed)
    n = len(d)
    hits = 0
    for _ in range(n_boot):
        s = []
        while len(s) < n:
            j = rng.randrange(0, n - block)
            s.extend(centred[j:j + block])
        if mean(s[:n]) >= m:
            hits += 1
    return (hits + 1) / (n_boot + 1)


def summary(rets, trades=None):
    lo, hi = block_bootstrap_sharpe_ci(rets, n_boot=400)
    out = {
        "days": len(rets),
        "total_return": total_return(rets),
        "cagr": cagr(rets),
        "vol_ann": stdev(rets) * math.sqrt(YEAR),
        "sharpe": sharpe(rets),
        "sharpe_ci95": [lo, hi],
        "max_drawdown": max_drawdown(rets),
        "psr_vs_0": psr(rets),
    }
    if trades is not None:
        closed = [t for t in trades if not t["reason"].endswith("_partial")]
        wins = [t for t in closed if t["pnl"] > 0]
        out["round_trips"] = len(closed)
        out["win_rate"] = len(wins) / len(closed) if closed else 0.0
    return out


def mc_expected_max_sr(series: list[list[float]], block: int = 20, reps: int = 500, seed: int = 20261206) -> float:
    """Expected maximum per-period Sharpe across trials under the null, by joint moving-block
    bootstrap of the demeaned trial return matrix. Resampling the same blocks for every trial
    keeps cross-trial correlation, autocorrelation and the sample length. Standard library only:
    block sums are precomputed, so each replication costs O(trials * blocks)."""
    n = min(len(s) for s in series)
    if n < 2 * block or len(series) < 1:
        return 0.0
    starts = n - block
    stats_ = []
    for s in series:
        s = s[:n]
        m = sum(s) / n
        z = [x - m for x in s]
        c1, c2 = [0.0], [0.0]
        for x in z:
            c1.append(c1[-1] + x)
            c2.append(c2[-1] + x * x)
        stats_.append(([c1[j + block] - c1[j] for j in range(starts)], [c2[j + block] - c2[j] for j in range(starts)]))
    rng = random.Random(seed)
    k = -(-n // block)
    total = 0.0
    for _ in range(reps):
        js = [rng.randrange(0, starts) for _ in range(k)]
        best = -1e9
        tn = k * block
        for b1, b2 in stats_:
            s1 = sum(b1[j] for j in js)
            s2 = sum(b2[j] for j in js)
            mu = s1 / tn
            var = (s2 - tn * mu * mu) / (tn - 1)
            if var > 0:
                best = max(best, mu / math.sqrt(var))
        total += best
    return total / reps

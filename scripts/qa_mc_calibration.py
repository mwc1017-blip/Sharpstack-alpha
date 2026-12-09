"""QA: is the Monte Carlo deflated-Sharpe gate calibrated?

Simulate many research programmes where NO trial has an edge (true mean 0), with the features
real strategy returns have: a common factor (cross-trial correlation ~0.7), serial dependence
(AR(1) on the factor), volatility clustering (GARCH(1,1)-style) and fat tails (Student t, 4 df).
In each programme, pick the best trial in-sample (worst-case selection) and apply the gate:
DSR = PSR(best, MC bar) >= 0.95. The share of programmes that pass is the false-positive rate;
it should be at or below 5%. A power scenario gives one trial a true annualized Sharpe of 1.5.

Scenarios vary sample length and the number of trials (cumulative multiple testing).
Uses the engine's own stdlib functions (sharpstack.stats). Writes reports/qa/mc_calibration.json.
Usage: python3 scripts/qa_mc_calibration.py [n_sims]
"""

import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sharpstack import stats  # noqa: E402

N_SIMS = int(sys.argv[1]) if len(sys.argv) > 1 else 200


def student_t(rng, df=4):
    z = rng.gauss(0, 1)
    c = rng.gammavariate(df / 2, 2.0)                      # chi-square(df)
    return z / math.sqrt(c / df) / math.sqrt(df / (df - 2))  # unit variance


def programme(rng, k, t, edge_ann=0.0):
    f, prev, var = [], 0.0, 1.0
    for _ in range(t):
        var = 0.05 + 0.90 * var + 0.05 * prev ** 2          # GARCH(1,1), unconditional var 1
        e = math.sqrt(var) * student_t(rng)
        prev = 0.1 * prev + e                                 # AR(1) factor
        f.append(prev)
    sd = 0.03
    trials = []
    for j in range(k):
        beta = math.sqrt(0.7)
        mu = (edge_ann / math.sqrt(365)) * sd if (edge_ann and j == 0) else 0.0
        trials.append([mu + sd * (beta * f[i] + math.sqrt(1 - 0.7) * student_t(rng)) for i in range(t)])
    return trials


def run(k, t, edge_ann=0.0, sims=N_SIMS, seed=1):
    rng = random.Random(seed)
    passed_mc = passed_v1 = passed_rc = 0
    bars = []
    for s in range(sims):
        trials = programme(rng, k, t, edge_ann)
        srs = [stats.sharpe(x, annualize=False) for x in trials]
        best = trials[max(range(k), key=lambda j: srs[j])]
        draws = stats.null_max_sr_draws(trials, block=20, reps=200, seed=s)
        bar = sum(draws) / len(draws)
        bars.append(bar * math.sqrt(365))
        passed_mc += stats.psr(best, bar) >= 0.95
        passed_v1 += stats.dsr(best, srs) >= 0.95
        p_rc = (1 + sum(1 for x in draws if x >= max(srs))) / (len(draws) + 1)   # White's Reality Check
        passed_rc += p_rc <= 0.05
    return {"trials": k, "days": t, "true_edge_ann_sharpe": edge_ann, "sims": sims,
            "pass_rate_mc_gate": passed_mc / sims, "pass_rate_reality_check": passed_rc / sims, "pass_rate_v1_gate": passed_v1 / sims,
            "mean_mc_bar_ann": sum(bars) / sims}


SCEN = [(20, 1000, 0.0, 1), (60, 1000, 0.0, 2), (60, 2500, 0.0, 3), (120, 2500, 0.0, 4), (60, 2500, 1.5, 5),
        (60, 1000, 1.5, 6)]


def _one(a):
    k, t, e, seed = a
    return run(k, t, edge_ann=e, seed=seed)


if __name__ == "__main__":
    from multiprocessing import Pool
    with Pool(4) as pool:
        scen = pool.map(_one, SCEN)
    (ROOT / "reports" / "qa").mkdir(parents=True, exist_ok=True)
    (ROOT / "reports" / "qa" / "mc_calibration.json").write_text(json.dumps(scen, indent=1))
    print(f"{'trials':>6} {'days':>5} {'edge':>5} {'sims':>5} {'MC bar':>7} {'pass MC-DSR':>12} {'pass v1':>8} {'pass RC':>8}")
    for r in scen:
        print(f"{r['trials']:6d} {r['days']:5d} {r['true_edge_ann_sharpe']:5.1f} {r['sims']:5d} {r['mean_mc_bar_ann']:7.3f} "
              f"{r['pass_rate_mc_gate']:12.3f} {r['pass_rate_v1_gate']:8.3f} {r['pass_rate_reality_check']:8.3f}")

"""QA: independent reproduction of Sharpe / PSR / DSR, and checks on the expected-max-Sharpe bar.

Independent of sharpstack/stats.py: uses numpy and its own formulas. Needs numpy (dev only;
the engine itself stays standard-library).

1. Recompute OOS Sharpe, PSR(0) and DSR per family from reports/oos_returns.csv.
2. Rebuild the 60-trial return matrix (pre-holdout) and compute the expected maximum Sharpe:
   a. the engine's method: Bailey/Lopez de Prado with N=60 and the cross-trial SR variance;
   b. same formula with N_eff from the eigenvalues of the trial correlation matrix;
   c. analytic null variance of the SR estimator (sample-length aware, ~1/T) with N and N_eff;
   d. Monte Carlo null: demean every trial, jointly block-bootstrap the whole matrix (keeps
      cross-trial correlation, autocorrelation and sample length), take max SR, 500 reps.
3. DSR of each family under each bar.
Writes reports/qa/independent_stats.json. Usage: python3 scripts/qa_independent_stats.py
"""

import csv
import json
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
N01 = NormalDist()
EULER = 0.5772156649015329
R = json.loads((ROOT / "reports" / "research.json").read_text())


def sr(x):
    x = np.asarray(x, float)
    return x.mean() / x.std(ddof=1)


def psr(x, sr0):
    x = np.asarray(x, float)
    s, t = sr(x), len(x)
    z = (x - x.mean()) / x.std(ddof=0)
    g3, g4 = (z ** 3).mean(), (z ** 4).mean()
    return N01.cdf((s - sr0) * np.sqrt(t - 1) / np.sqrt(1 - g3 * s + (g4 - 1) / 4 * s * s))


def emax(n, sd):
    return sd * ((1 - EULER) * N01.inv_cdf(1 - 1 / n) + EULER * N01.inv_cdf(1 - 1 / (n * np.e)))


# 1. reproduce from the CSV the engine wrote
cols = {}
with open(ROOT / "reports" / "oos_returns.csv") as f:
    for row in csv.DictReader(f):
        for k, v in row.items():
            if k != "day" and v != "":
                cols.setdefault(k, []).append(float(v))
repro = {}
for fam, f in R["families"].items():
    x = cols[fam]
    repro[fam] = {"sharpe_engine": f["oos"]["sharpe"], "sharpe_independent": sr(x) * np.sqrt(365),
                  "psr0_engine": f["oos"]["psr_vs_0"], "psr0_independent": psr(x, 0.0),
                  "dsr_engine": f["dsr"]}

# 2. trial matrix
from sharpstack.research import GATES, _run, _window  # noqa: E402
from sharpstack.market import Panel  # noqa: E402
from sharpstack.strategies import research_grid  # noqa: E402

p = Panel.load()
i0, i1 = p.index[GATES["research_start"]] - 1, len(p.dates) - 1
M = []
for s in research_grid():
    _, rets = _run(p, s, i0, i1)
    M.append(_window(rets, GATES["research_start"], GATES["holdout_start"]))
M = np.array(M)                     # trials x T
n, T = M.shape
srs = M.mean(1) / M.std(1, ddof=1)
C = np.corrcoef(M)
lam = np.clip(np.linalg.eigvalsh(C), 0, None)
n_eff = float(lam.sum() ** 2 / (lam ** 2).sum())
bars = {
    "a_engine_N60_crossvar": emax(n, srs.std(ddof=1)),
    "b_Neff_crossvar": emax(max(2, n_eff), srs.std(ddof=1)),
    "c1_N60_analytic_1overT": emax(n, np.sqrt(1 / T)),
    "c2_Neff_analytic_1overT": emax(max(2, n_eff), np.sqrt(1 / T)),
}
rng = np.random.default_rng(20261206)
Z = M - M.mean(1, keepdims=True)
block, maxes = 20, []
for _ in range(500):
    starts = rng.integers(0, T - block, size=T // block + 1)
    idx = np.concatenate([np.arange(s0, s0 + block) for s0 in starts])[:T]
    B = Z[:, idx]
    maxes.append((B.mean(1) / B.std(1, ddof=1)).max())
bars["d_montecarlo_joint_block_bootstrap"] = float(np.mean(maxes))
bars_ann = {k: float(v * np.sqrt(365)) for k, v in bars.items()}

dsr_table = {fam: {k: psr(cols[fam], v) for k, v in bars.items()} for fam in R["families"]}
out = {"T_days": T, "trials": n, "effective_trials_eigen": n_eff,
       "mean_pairwise_corr": float((C.sum() - n) / (n * n - n)),
       "expected_max_sr_annualized": bars_ann, "reproduction": repro, "dsr_by_bar": dsr_table,
       "montecarlo_max_sr_ann_p95": float(np.percentile(maxes, 95) * np.sqrt(365))}
(ROOT / "reports" / "qa").mkdir(parents=True, exist_ok=True)
(ROOT / "reports" / "qa" / "independent_stats.json").write_text(json.dumps(out, indent=1, default=float))

print(f"T={T} days, trials={n}, effective trials (eigen)={n_eff:.1f}, mean pairwise corr={out['mean_pairwise_corr']:.2f}")
print("\nReproduction (engine vs independent):")
for fam, r in repro.items():
    print(f"  {fam:10s} Sharpe {r['sharpe_engine']:.4f} vs {r['sharpe_independent']:.4f} | "
          f"PSR(0) {r['psr0_engine']:.4f} vs {r['psr0_independent']:.4f} | DSR engine {r['dsr_engine']:.4f} vs {dsr_table[fam]['a_engine_N60_crossvar']:.4f}")
print("\nExpected max Sharpe under the null (annualized):")
for k, v in bars_ann.items():
    print(f"  {k:36s} {v:.3f}")
print(f"  Monte Carlo 95th percentile of max     {out['montecarlo_max_sr_ann_p95']:.3f}")
print("\nDSR by bar:")
print(f"  {'family':10s}" + "".join(f"{k[:14]:>16s}" for k in bars))
for fam, d in dsr_table.items():
    print(f"  {fam:10s}" + "".join(f"{v:16.3f}" for v in d.values()))

# 4. The alpha question: Sharpe of EXCESS return over BTC buy-and-hold, with a Monte Carlo
#    null built the same way on the trials' excess returns.
btc = np.array(cols["bench_btc_hold"])
from sharpstack.strategies import HoldBTC  # noqa: E402
_, br = _run(p, HoldBTC(params={}), i0, i1)
btc_pre = np.array(_window(br, GATES["research_start"], GATES["holdout_start"]))
X = M - btc_pre[None, :]
Zx = X - X.mean(1, keepdims=True)
mx = []
for _ in range(500):
    starts = rng.integers(0, T - block, size=T // block + 1)
    idx = np.concatenate([np.arange(s0, s0 + block) for s0 in starts])[:T]
    B = Zx[:, idx]
    mx.append((B.mean(1) / B.std(1, ddof=1)).max())
bar_x = float(np.mean(mx))
print(f"\nExcess over BTC buy-and-hold (Monte Carlo null bar {bar_x * np.sqrt(365):.3f} annualized):")
out["excess_vs_btc"] = {"mc_bar_ann": bar_x * np.sqrt(365), "families": {}}
for fam in R["families"]:
    e = np.array(cols[fam]) - btc
    d = {"excess_sharpe_ann": float(sr(e) * np.sqrt(365)), "psr_vs_0": psr(e, 0.0), "dsr_mc": psr(e, bar_x)}
    out["excess_vs_btc"]["families"][fam] = d
    print(f"  {fam:10s} excess Sharpe {d['excess_sharpe_ann']:6.3f}  PSR(0) {d['psr_vs_0']:.3f}  DSR(MC) {d['dsr_mc']:.3f}")
(ROOT / "reports" / "qa" / "independent_stats.json").write_text(json.dumps(out, indent=1, default=float))

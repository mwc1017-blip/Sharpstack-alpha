"""Walk-forward research, untouched holdout, benchmarks, null models and verdicts.

Procedure (all fixed in config/gates.json before the first run):
 1. Run every configuration in strategies.research_grid() (each is a counted trial)
    and the benchmarks over research_start..latest, net of costs. Research runs have
    the kill switch off so that daily return series can be sliced into folds; the
    stitched out-of-sample (OOS) series is then checked against the kill switch.
 2. Walk-forward: expanding train window from research_start; test windows of
    test_window_days from first_test_start up to holdout_start. In each fold, per
    family, the config with the best TRAIN Sharpe is chosen and its TEST returns are
    stitched. A config switch at a fold boundary is charged switch_cost.
 3. Deflated Sharpe ratio of the stitched OOS series against all trials.
 4. Selection null: random-k portfolios (same k, same rebalance) over the same OOS days.
 5. Holdout: per family, the config with the best Sharpe on ALL pre-holdout data is
    evaluated once on holdout_start..latest.
 6. Stress: OOS with costs doubled.
 7. Each family gets a verdict with reason codes; every trial and verdict is appended
    to the hash-chained ledger.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
from pathlib import Path

from . import stats
from .costs import CostModel
from .engine import Portfolio, RiskLimits
from .ledger import Ledger
from .market import Panel
from .strategies import RandomK, benchmarks, research_grid

ROOT = Path(__file__).resolve().parent.parent
GATES = json.loads((ROOT / "config" / "gates.json").read_text())


def _run(panel, strat, i0, i1, cost_mult=1.0):
    lim = RiskLimits(kill_dd=None)
    pf = Portfolio(panel, strat, CostModel(cost_mult=cost_mult), lim, record_events=False)
    res = pf.run(i0, i1)
    rets = dict(zip(res.dates[1:], res.returns))
    return res, rets


def _expo(res) -> dict:
    """Gross exposure that earned each date's return (held at the previous close)."""
    return dict(zip(res.dates[1:], res.exposure[:-1]))


def family_benchmark(fam: str) -> str:
    """The benchmark a family is judged against (gates v2.1): BTC for BTC timing, the
    equal-weight liquid universe for altcoin strategies. BTC hold stays a reported reference."""
    if fam.startswith("sub_"):
        from .submissions import load_registry
        for s in load_registry()["submissions"]:
            if s["family"] == fam:
                return s["benchmark"]
    return GATES["gates"].get("benchmark_by_family", {}).get(fam, GATES["gates"]["excess_benchmark"])


def matched_excess(strat: list[float], bench: list[float], exposure: list[float]) -> list[float]:
    """Excess over an exposure-matched benchmark: the benchmark scaled to the strategy's average
    gross exposure, the rest in cash at 0%. A strategy that is half in cash is compared with
    half the benchmark, not all of it."""
    beta = sum(exposure) / len(exposure) if exposure else 1.0
    return [a - beta * b for a, b in zip(strat, bench)]


def _folds(dates):
    g = GATES
    start = dt.date.fromisoformat(g["first_test_start"])
    end = dt.date.fromisoformat(g["holdout_start"])
    out = []
    while start < end:
        stop = min(start + dt.timedelta(days=g["test_window_days"]), end)
        out.append((g["research_start"], start.isoformat(), stop.isoformat()))
        start = stop
    return out  # (train_from, test_from, test_to_exclusive); train is [train_from, test_from)


def _window(rets: dict, a: str, b: str):
    return [rets[d] for d in sorted(rets) if a <= d < b]


def run(log=print, n_random=40) -> dict:
    panel = Panel.load()
    from . import funding
    funding.attach(panel, funding.load())
    from . import altdata
    altdata.attach(panel, altdata.load_oi(), altdata.load_taker())
    altdata.attach_hourly(panel, altdata.load_hourly())
    hman = json.loads(altdata.HOURLY_MANIFEST.read_text()) if altdata.HOURLY_MANIFEST.exists() else None
    aman = json.loads(altdata.OI_MANIFEST.read_text()) if altdata.OI_MANIFEST.exists() else None
    fman = json.loads(funding.MANIFEST.read_text()) if funding.MANIFEST.exists() else None
    latest = panel.dates[-1]
    g = GATES
    i0 = panel.index[next(d for d in panel.dates if d >= g["research_start"])] - 1
    i1 = len(panel.dates) - 1
    ledger = Ledger(ROOT / "ledger" / "research.jsonl")
    manifest = json.loads((ROOT / "data" / "manifest.json").read_text())
    key = f"{manifest['raw_sha256_digest']}|{latest}|{json.dumps(g, sort_keys=True)}"
    if fman:  # E1 onward: the funding archive is part of the run's data
        key += f"|funding:{fman['digest']}"
    if aman:  # E2 onward: OI archive digest; taker share is derived from the checksummed klines
        key += f"|oi:{aman['digest']}"
    if hman:  # E3 registered fill: hourly klines digest
        key += f"|hourly:{hman['digest']}"
    run_id = hashlib.sha256(key.encode()).hexdigest()[:16]
    ledger.append("run_started", {"run_id": run_id, "data_digest": manifest["raw_sha256_digest"],
                                  "latest_bar": latest, "symbols": len(panel.symbols),
                                  "quality_failures": panel.quality_failures, "gates": g,
                                  **({"funding_digest": fman["digest"], "funding_files": fman["files"]} if fman else {})})
    grid = research_grid()
    log(f"panel {panel.dates[0]}..{latest}, {len(panel.symbols)} symbols; {len(grid)} trials")

    series: dict[str, dict] = {}
    results: dict[str, object] = {}
    for s in grid + benchmarks():
        res, rets = _run(panel, s, i0, i1)
        series[s.id], results[s.id] = rets, res
    log("grid done")

    pre = lambda r: _window(r, g["research_start"], g["holdout_start"])  # noqa: E731
    hold = lambda r: _window(r, g["holdout_start"], "9999")  # noqa: E731
    trial_srs = [stats.sharpe(pre(series[s.id]), annualize=False) for s in grid]
    # Cumulative multiple-testing account: every configuration ever registered in this ledger
    # counts as a trial, including ones later removed from the grid.
    current = {s.id for s in grid}
    past: dict[str, float] = {}
    for rec in ledger.records():
        if rec["kind"] == "strategy_registered" and rec["payload"]["strategy"] not in current:
            past[rec["payload"]["strategy"]] = rec["payload"]["pre_holdout_sharpe"] / (365 ** 0.5)
    if past:
        raise SystemExit(f"strategies registered in the ledger are missing from the grid: {sorted(past)}. "
                         "Grid entries are never removed (every trial must stay re-runnable).")
    trial_pre = [pre(series[s.id]) for s in grid]
    dm = GATES["dsr_method"]
    bar = stats.mc_expected_max_sr(trial_pre, dm["block_days"], dm["reps"], dm["seed"])
    bench_pre = pre(series[next(b.id for b in benchmarks() if b.family == GATES["gates"]["excess_benchmark"])])
    bar_x = stats.mc_expected_max_sr([[a - b for a, b in zip(t, bench_pre)] for t in trial_pre],
                                     dm["block_days"], dm["reps"], dm["seed"])
    folds = _folds(panel.dates)
    oos_from, oos_to = folds[0][1], g["holdout_start"]
    win = lambda r: _window(r, oos_from, oos_to)  # noqa: E731
    # Gates v2.1: excess return is measured against each family's own benchmark, scaled to the
    # strategy's average exposure. The null for it is the max Sharpe of the matched excess series
    # over EVERY registered trial, all demeaned and resampled with the same blocks over the OOS
    # window. White's Reality Check p-values (same nulls) are reported as a cross-check.
    rc_null = stats.null_max_sr_draws([win(series[s.id]) for s in grid], dm["block_days"], dm["reps"], dm["seed"])
    bser = {b.family: win(series[b.id]) for b in benchmarks()}
    xs = [matched_excess(win(series[s.id]), bser[family_benchmark(s.family)], win(_expo(results[s.id])))
          for s in grid]
    rc_null_x = stats.null_max_sr_draws(xs, dm["block_days"], dm["reps"], dm["seed"])
    bar_mx = sum(rc_null_x) / len(rc_null_x)
    for s in grid:
        ledger.append("strategy_registered", {"run_id": run_id, "strategy": s.id,
                                              "pre_holdout_sharpe": round(stats.sharpe(pre(series[s.id])), 4)})

    families = sorted({s.family for s in grid})
    report = {"run_id": run_id, "latest_bar": latest, "trials": len(trial_srs),
              "trials_this_run": len(grid), "folds": folds,
              "expected_max_sr_null_ann": bar * (365 ** 0.5),
              "expected_max_excess_sr_null_ann": bar_x * (365 ** 0.5),
              "expected_max_sr_v1_bailey_ann": stats.expected_max_sr(trial_srs) * (365 ** 0.5),
              "gates_version": GATES.get("version", 1),
              "reality_check_null_p95_ann": _q95(rc_null),
              "reality_check_null_p95_excess_ann": _q95(rc_null_x),
              "expected_max_matched_excess_sr_null_ann": bar_mx * (365 ** 0.5),
              "families": {}, "benchmarks": {}}

    for b in benchmarks():
        r = series[b.id]
        report["benchmarks"][b.family] = {
            "oos": stats.summary(_window(r, oos_from, oos_to)),
            "holdout": stats.summary(hold(r)),
            "oos_series": _window(r, oos_from, oos_to),
        }

    for fam in families:
        members = [s for s in grid if s.family == fam]
        stitched, stitched_2x, stitched_expo, picks, prev = [], [], [], [], None
        for tr_from, te_from, te_to in folds:
            best = max(members, key=lambda s: stats.sharpe(_window(series[s.id], tr_from, te_from)))
            picks.append({"test_from": te_from, "test_to": te_to, "strategy": best.id})
            seg = _window(series[best.id], te_from, te_to)
            stitched_expo += _window(_expo(results[best.id]), te_from, te_to)
            if prev is not None and prev != best.id and seg:
                seg[0] -= g["switch_cost"]
            stitched += seg
            prev = best.id
        # 2x cost stress: re-run each picked config with doubled costs
        cache2 = {}
        for p in picks:
            if p["strategy"] not in cache2:
                strat = next(s for s in members if s.id == p["strategy"])
                cache2[p["strategy"]] = _run(panel, type(strat)(params=strat.params, rebalance_every=strat.rebalance_every), i0, i1, cost_mult=2.0)[1]
            seg = _window(cache2[p["strategy"]], p["test_from"], p["test_to"])
            stitched_2x += seg
        # closed trades of picked configs inside their test windows
        trades = []
        for p in picks:
            trades += [t for t in results[p["strategy"]].trades
                       if t["closed"] and p["test_from"] <= t["closed"] < p["test_to"]]
        # holdout: best on all pre-holdout data, evaluated once
        hpick = max(members, key=lambda s: stats.sharpe(pre(series[s.id])))
        hrets = hold(series[hpick.id])
        htrades = [t for t in results[hpick.id].trades if t["closed"] and t["closed"] >= g["holdout_start"]]
        # selection null
        rand_pct = None
        if fam in ("xs_mom", "xs_rev", "breakout", "taker_flow", "taker_flow_h1", "funding_xs") or (
                fam.startswith("sub_") and "k" in hpick.params):
            k = hpick.params.get("k", 10)
            rb = hpick.rebalance_every if fam != "breakout" else 7
            srs = []
            for seed in range(n_random):
                rk = RandomK(params={"k": k, "seed": seed, "rebalance": rb}, rebalance_every=rb)
                _, rr = _run(panel, rk, i0, i1)
                srs.append(stats.sharpe(_window(rr, oos_from, oos_to)))
            oos_sr = stats.sharpe(stitched)
            rand_pct = sum(1 for x in srs if x < oos_sr) / len(srs)
            report.setdefault("random_k", {})[fam] = {"k": k, "rebalance": rb, "sharpes": srs}
        # kill switch check on stitched OOS
        dd = stats.max_drawdown(stitched)
        oos = stats.summary(stitched, trades)
        fb = family_benchmark(fam)
        mx = matched_excess(stitched, report["benchmarks"][fb]["oos_series"], stitched_expo)
        sr_ = stats.sharpe(stitched, annualize=False)
        sr_x = stats.sharpe(mx, annualize=False)
        fam_rep = {
            "oos": oos,
            "benchmark": fb,
            "avg_exposure": sum(stitched_expo) / len(stitched_expo),
            "matched_excess_sharpe": stats.sharpe(mx),
            "matched_excess_dsr": stats.psr(mx, bar_mx),
            "reality_check_p": _rc_p(rc_null, sr_),
            "excess_reality_check_p": _rc_p(rc_null_x, sr_x),
            "oos_2x_cost": stats.summary(stitched_2x),
            "dsr": stats.psr(stitched, bar),
            "dsr_v1_bailey": stats.dsr(stitched, trial_srs),
            "excess_sharpe_vs_benchmark": stats.sharpe([a - b for a, b in zip(stitched, report["benchmarks"][GATES["gates"]["excess_benchmark"]]["oos_series"])]),
            "excess_dsr": stats.psr([a - b for a, b in zip(stitched, report["benchmarks"][GATES["gates"]["excess_benchmark"]]["oos_series"])], bar_x),
            "random_k_percentile": rand_pct,
            "picks": picks,
            "holdout_pick": hpick.id,
            "holdout": stats.summary(hrets, htrades),
            "kill_switch_would_trip_oos": dd >= g["risk_limits_paper"]["kill_dd"],
            "oos_series": stitched,
            "excess_vs_ew_pvalue": stats.paired_excess_pvalue(
                stitched, report["benchmarks"]["bench_ew_universe"]["oos_series"]),
            "excess_vs_btc_pvalue": stats.paired_excess_pvalue(
                stitched, report["benchmarks"]["bench_btc_hold"]["oos_series"]),
        }
        fam_rep["verdict"], fam_rep["reasons"] = _verdict(fam_rep, report["benchmarks"])
        if fam.startswith("sub_"):  # research-repo submission: prospective holdout (submissions.py)
            from .submissions import prospective_reason
            why = prospective_reason(fam, latest)
            if why:
                fam_rep["verdict"], fam_rep["reasons"] = "rejected", fam_rep["reasons"] + [why]
        report["families"][fam] = fam_rep
        ledger.append("strategy_accepted" if fam_rep["verdict"] == "accepted_for_paper" else "strategy_rejected",
                      {"run_id": run_id, "family": fam, "reasons": fam_rep["reasons"], "benchmark": fb,
                       "matched_excess_dsr": _r4(fam_rep["matched_excess_dsr"]),
                       "reality_check_p": _r4(fam_rep["reality_check_p"]),
                       "excess_reality_check_p": _r4(fam_rep["excess_reality_check_p"]),
                       "oos_sharpe": round(oos["sharpe"], 4), "dsr": round(fam_rep["dsr"], 4),
                       "excess_dsr": round(fam_rep["excess_dsr"], 4), "gates_version": GATES.get("version", 1),
                       "holdout_pick": hpick.id, "holdout_sharpe": round(fam_rep["holdout"]["sharpe"], 4)})
        log(f"{fam}: {fam_rep['verdict']} {fam_rep['reasons']}")

    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "research.json").write_text(json.dumps(report, indent=1, default=float))
    _write_curves(out, report)
    report["report_sha256"] = hashlib.sha256((out / "research.json").read_bytes()).hexdigest()
    ledger.append("run_finished", {"run_id": run_id, "report_sha256": report["report_sha256"]})
    return report


def _q95(d):
    if not d:
        return None
    return sorted(d)[int(0.95 * len(d))] * (365 ** 0.5)


def _rc_p(d, sr):
    if not d:
        return None
    return (1 + sum(1 for x in d if x >= sr)) / (len(d) + 1)


def _r4(x):
    return None if x is None else round(x, 4)


def _verdict(f, bench):
    gt = GATES["gates"]
    reasons = []
    oos = f["oos"]
    if oos["sharpe"] < gt["oos_sharpe_min"]:
        reasons.append("OOS_SHARPE_BELOW_MIN")
    must = [f["benchmark"]] if "benchmark_by_family" in gt else gt["oos_sharpe_must_exceed_benchmarks"]
    for b in must:
        if oos["sharpe"] <= bench[b]["oos"]["sharpe"]:
            reasons.append(f"OOS_SHARPE_NOT_ABOVE_{b.upper()}")
    if f["dsr"] < gt["dsr_min"]:
        reasons.append("DSR_BELOW_MIN")
    if "benchmark_by_family" in gt:
        if f["matched_excess_dsr"] < gt["excess_dsr_min"]:
            reasons.append("EXCESS_VS_MATCHED_" + f["benchmark"].upper() + "_DSR_BELOW_MIN")
    elif "excess_dsr_min" in gt and f["excess_dsr"] < gt["excess_dsr_min"]:
        reasons.append("EXCESS_VS_" + gt["excess_benchmark"].upper() + "_DSR_BELOW_MIN")
    if f["random_k_percentile"] is not None and f["random_k_percentile"] < gt["random_k_percentile_min"]:
        reasons.append("NOT_BETTER_THAN_RANDOM_SELECTION")
    if f["holdout"]["sharpe"] <= gt["holdout_sharpe_min"]:
        reasons.append("HOLDOUT_SHARPE_NOT_POSITIVE")
    if f["oos_2x_cost"]["sharpe"] <= gt["stress_2x_cost_oos_sharpe_min"]:
        reasons.append("FAILS_2X_COST_STRESS")
    if oos.get("round_trips", 0) < gt["min_round_trips_oos"]:
        reasons.append("TOO_FEW_TRADES")
    if oos["max_drawdown"] > gt["max_drawdown_oos_max"]:
        reasons.append("DRAWDOWN_ABOVE_MAX")
    return ("accepted_for_paper" if not reasons else "rejected"), reasons


def _write_curves(out: Path, report: dict) -> None:
    rows = {}
    for name, f in list(report["families"].items()) + list(report["benchmarks"].items()):
        rows[name] = f["oos_series"]
    with open(out / "oos_returns.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        names = sorted(rows)
        w.writerow(["day"] + names)
        n = max(len(v) for v in rows.values())
        for i in range(n):
            w.writerow([i] + [f"{rows[k][i]:.8f}" if i < len(rows[k]) else "" for k in names])

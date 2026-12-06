"""Static HTML dashboard: reports/dashboard.html. No external assets, no network."""

from __future__ import annotations

import html
import json
import math
from pathlib import Path

from . import stats
from .ledger import verify

ROOT = Path(__file__).resolve().parent.parent
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
SERIES_DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
ORDER = ["tsmom_btc", "xs_mom", "xs_rev", "breakout", "bench_btc_hold", "bench_ew_universe", "bench_cash"]


def pct(x, d=1):
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x * 100:.{d}f}%"


def num(x, d=2):
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{d}f}"


def _curve(rets):
    e, out = 1.0, [1.0]
    for r in rets:
        e *= 1 + r
        out.append(e)
    return out


def _dd(curve):
    peak, out = curve[0], []
    for v in curve:
        peak = max(peak, v)
        out.append(v / peak - 1)
    return out


def svg_lines(series: dict[str, list[float]], labels: list[str], title: str, log=False, fmt="x",
              height=260) -> str:
    """Multi-line SVG with a hover crosshair. series: name -> values (same length as labels)."""
    w, h, pl, pr, pt, pb = 900, height, 56, 120, 12, 28
    vals = [v for s in series.values() for v in s if v is not None and (not log or v > 0)]
    if not vals:
        return "<p>No data yet.</p>"
    f = (lambda v: math.log(v)) if log else (lambda v: v)
    lo, hi = min(map(f, vals)), max(map(f, vals))
    if hi - lo < 1e-9:
        hi, lo = hi + 1, lo - 1
    n = max(len(s) for s in series.values())
    X = lambda i: pl + (w - pl - pr) * i / max(1, n - 1)  # noqa: E731
    Y = lambda v: pt + (h - pt - pb) * (1 - (f(v) - lo) / (hi - lo))  # noqa: E731
    parts = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="{html.escape(title)}">']
    ticks = 5
    for k in range(ticks + 1):
        fv = lo + (hi - lo) * k / ticks
        v = math.exp(fv) if log else fv
        y = Y(v)
        lab = f"{v:.2f}x" if fmt == "x" else f"{v * 100:.0f}%"
        parts.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>'
                     f'<text x="{pl - 6}" y="{y + 4:.1f}" class="axis" text-anchor="end">{lab}</text>')
    for k in range(0, n, max(1, n // 6)):
        parts.append(f'<text x="{X(k):.1f}" y="{h - 8}" class="axis" text-anchor="middle">{labels[k] if k < len(labels) else ""}</text>')
    for idx, (name, s) in enumerate(series.items()):
        pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(s) if v is not None and (not log or v > 0))
        parts.append(f'<polyline points="{pts}" class="line s{idx}" fill="none" stroke-width="2"/>')
        if s and len(series) <= 4:
            parts.append(f'<text x="{X(len(s) - 1) + 6:.1f}" y="{Y(s[-1]) + 4:.1f}" class="dl">{html.escape(name)}</text>')
    parts.append(f'<line class="xh" x1="0" x2="0" y1="{pt}" y2="{h - pb}" visibility="hidden"/>')
    parts.append(f'<rect x="{pl}" y="{pt}" width="{w - pl - pr}" height="{h - pt - pb}" fill="transparent" class="hit"/>')
    parts.append("</svg>")
    data = json.dumps({"labels": labels, "series": {k: [None if v is None else round(v, 5) for v in s] for k, s in series.items()},
                       "fmt": fmt, "pl": pl, "pr": pr, "w": w, "n": n})
    legend = "".join(f'<span class="lg"><i class="sw s{i}"></i>{html.escape(k)}</span>' for i, k in enumerate(series))
    return (f'<figure class="viz" data-chart=\'{html.escape(data)}\'><figcaption>{html.escape(title)}</figcaption>'
            f'<div class="legend">{legend}</div>' + "".join(parts) + '<div class="tip" hidden></div></figure>')


def build() -> Path:
    R = json.loads((ROOT / "reports" / "research.json").read_text())
    P = json.loads(p.read_text()) if (p := ROOT / "reports" / "paper.json").exists() else None
    led_r = verify(ROOT / "ledger" / "research.jsonl")
    led_p = verify(ROOT / "ledger" / "paper.jsonl")
    manifest = json.loads((ROOT / "data" / "manifest.json").read_text()) if (ROOT / "data" / "manifest.json").exists() else {}

    rows = {**R["families"], **R["benchmarks"]}
    names = [k for k in ORDER if k in rows and k != "bench_cash"]
    curves = {k: _curve(rows[k]["oos_series"]) for k in names}
    labels = _oos_labels(R)
    chart_eq = svg_lines(curves, labels, "Walk-forward out-of-sample equity, net of costs (log scale, start = 1.0x)", log=True)
    chart_dd = svg_lines({k: _dd(v) for k, v in curves.items()}, labels, "Out-of-sample drawdown", fmt="pct", height=200)

    def fam_row(k):
        f = rows[k]
        o, ho = f["oos"], f["holdout"]
        is_b = k.startswith("bench")
        verdict = "benchmark" if is_b else f["verdict"]
        cls = "bm" if is_b else ("ok" if verdict.startswith("accepted") else "rej")
        reasons = "" if is_b else ", ".join(f["reasons"])
        return (f"<tr class='{cls}'><td>{k}</td><td>{num(o['sharpe'])}</td><td>{num(o['sharpe_ci95'][0])} to {num(o['sharpe_ci95'][1])}</td>"
                f"<td>{pct(o['cagr'])}</td><td>{pct(o['max_drawdown'])}</td><td>{'' if is_b else num(f['dsr'])}</td>"
                f"<td>{'' if is_b else html.escape(f.get('benchmark', 'bench_btc_hold').replace('bench_', ''))}</td>"
                f"<td>{'' if is_b or 'avg_exposure' not in f else pct(f['avg_exposure'], 0)}</td>"
                f"<td>{'' if is_b else num(f.get('matched_excess_sharpe'))}</td><td>{'' if is_b else num(f.get('matched_excess_dsr'))}</td>"
                f"<td>{'' if is_b else num(f.get('excess_sharpe_vs_benchmark'))}</td>"
                f"<td>{'' if is_b or f.get('random_k_percentile') is None else pct(f['random_k_percentile'], 0)}</td>"
                f"<td>{'' if is_b else num(f['oos_2x_cost']['sharpe'])}</td><td>{o.get('round_trips', '')}</td>"
                f"<td>{num(ho['sharpe'])}</td><td>{pct(ho['total_return'])}</td><td>{pct(ho['max_drawdown'])}</td>"
                f"<td><b>{verdict}</b><br><small>{html.escape(reasons)}</small></td></tr>")

    table = "".join(fam_row(k) for k in ORDER if k in rows)
    picks = "".join(f"<tr><td>{k}</td><td>{html.escape(R['families'][k]['holdout_pick'])}</td><td>"
                    + "<br>".join(f"{p['test_from']}: {html.escape(p['strategy'])}" for p in R["families"][k]["picks"])
                    + "</td></tr>" for k in ORDER if k in R["families"])
    paper_html = _paper(P)
    status_ok = led_r["ok"] and led_p["ok"]
    body = f"""
<header><h1>SharpStack Alpha</h1>
<p class="sub">Simulated only. No real orders, no wallet, no keys. Market: Binance spot USDT pairs, daily bars, point-in-time top-30 liquidity universe including later-delisted coins.</p>
<div class="kpis">
<div class="kpi"><span>Latest verified bar</span><b>{R['latest_bar']}</b></div>
<div class="kpi"><span>Trials counted</span><b>{R['trials']}</b></div>
<div class="kpi"><span>Qualified (passed all gates)</span><b>{sum(1 for f in R['families'].values() if f['verdict'].startswith('accepted'))} of {len(R['families'])}</b></div>
<div class="kpi"><span>Ledgers</span><b class="{'good' if status_ok else 'bad'}">{'chain OK' if status_ok else 'TAMPERED'}</b><small>research {led_r['records']} / paper {led_p['records']} records</small></div>
<div class="kpi"><span>Data files verified</span><b>{manifest.get('files_verified', 'n/a')}</b><small>{len(manifest.get('files_refused', {}))} not published yet or missing (HTTP 404); {sum(1 for v in manifest.get('files_refused', {}).values() if v == 'checksum_mismatch')} checksum failures</small></div>
</div></header>
<section><h2>Research verdicts (walk-forward OOS {labels[0]} to {labels[-1]}; holdout {R.get('folds') and '2025-12-01'} onward)</h2>
<div class="tw"><table><thead><tr><th>Strategy family</th><th>OOS Sharpe</th><th>95% CI (block bootstrap)</th><th>CAGR</th><th>Max DD</th><th>Deflated SR</th><th>Own benchmark</th><th>Avg exposure</th><th>Excess Sharpe vs matched benchmark</th><th>Excess DSR (gate)</th><th>Excess Sharpe vs BTC hold (reference)</th><th>Beats random-k</th><th>Sharpe at 2x costs</th><th>Round trips</th><th>Holdout Sharpe</th><th>Holdout return</th><th>Holdout max DD</th><th>Verdict</th></tr></thead><tbody>{table}</tbody></table></div>
<p class="note">Gates v{R.get('gates_version', 1)}. Luck bar = expected maximum Sharpe of the best of {R['trials']} correlated trials under the null, by joint block bootstrap: {num(R['expected_max_sr_null_ann'])} annualized (the v1 bar was {num(R.get('expected_max_sr_v1_bailey_ann'))}). Each family is judged against its own benchmark (BTC hold for BTC timing, the equal-weight universe for altcoin strategies), scaled to the strategy's average exposure; the luck bar for that excess is {num(R.get('expected_max_matched_excess_sr_null_ann'))}. Deflated SR = probability the OOS Sharpe beats the bar; both must reach 0.95. The gate's false-positive rate on simulated no-edge data was 2.5-8% (reports/qa/mc_calibration.json). Gates: config/gates.json.</p>
{chart_eq}{chart_dd}
<details><summary>Configuration chosen in each walk-forward fold</summary><div class="tw"><table><thead><tr><th>Family</th><th>Holdout / paper pick</th><th>Fold picks</th></tr></thead><tbody>{picks}</tbody></table></div></details>
</section>
<section><h2>Forward paper trading</h2>{paper_html}</section>
"""
    out = ROOT / "reports" / "dashboard.html"
    out.write_text(PAGE.replace("{{BODY}}", body))
    return out


def _oos_labels(R):
    import datetime as dt
    start = dt.date.fromisoformat(R["folds"][0][1])
    n = len(next(iter(R["families"].values()))["oos_series"]) + 1
    return [(start + dt.timedelta(days=i - 1)).isoformat() for i in range(n)]


def _paper(P):
    import datetime as dt
    if not P:
        return "<p>Paper book not initialised.</p>"
    last = P.get("last_run_utc")
    stale = True
    if last:
        age = dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
        stale = age > dt.timedelta(hours=30)
    head = (f"<div class='kpis'><div class='kpi'><span>Book</span><b>{html.escape(str(P.get('book')))}</b><small>frozen {P['frozen_at_utc']}</small></div>"
            f"<div class='kpi'><span>Last run</span><b class=\"{'bad' if stale else 'good'}\">{last or 'never'}</b><small>{'STALE: no run in 30h' if stale else 'on schedule'}</small></div>"
            f"<div class='kpi'><span>Latest complete close</span><b>{P.get('latest_complete_close') or 'n/a'}</b></div>"
            f"<div class='kpi'><span>Missed runs</span><b class=\"{'bad' if P['missed_runs'] else 'good'}\">{len(P['missed_runs'])}</b><small>{', '.join(P['missed_runs'][-5:])}</small></div>"
            f"<div class='kpi'><span>Decisions missed / orders expired</span><b>{P['decisions_missed']} / {P['orders_expired']}</b></div></div>"
            "<p class='note'>Fills use the open of the first whole hour after each decision timestamp (Binance 1h archive), so a late run can never fill at an earlier price. "
            "<b>experimental</b> = failed historical qualification; tracked forward for evidence only.</p>")
    rows, curves, labels = [], {}, []
    for sid, s in P["strategies"].items():
        eq = s["equity"]
        cap = 100_000.0
        cur = eq[-1] if eq else cap
        dd = max(s["drawdown"]) if s["drawdown"] else 0.0
        pos = ", ".join(f"{k} {v * 100:.0f}%" for k, v in sorted(s["positions"].items())) or "cash"
        rows.append(f"<tr><td>{html.escape(sid)}</td><td><b>{s['label']}</b></td><td>${cur:,.0f}</td><td>{pct(cur / cap - 1, 2)}</td>"
                    f"<td>${s['realized_pnl']:,.0f}</td><td>${s['unrealized_pnl']:,.0f}</td><td>${s['costs_paid']:,.0f}</td><td>{pct(dd)}</td>"
                    f"<td>{pct(s['exposure'][-1], 0) if s['exposure'] else '0%'}</td><td>{html.escape(pos)}</td>"
                    f"<td>{s['decisions']} / {s['fills']} / {s['open_orders']}</td>"
                    f"<td>{'HALTED ' + s['halted_on'] if s['halted_on'] else 'active'}</td></tr>")
        if len(eq) > 1:
            curves[s["family"]] = [v / cap for v in eq]
            labels = s["dates"]
    trades = []
    for sid, s in P["strategies"].items():
        for t in s["trades"][-10:]:
            trades.append(f"<tr><td>{html.escape(sid)}</td><td>{t['symbol']}</td><td>{t['opened']}</td><td>{t['closed']}</td><td>{t['reason']}</td><td>${t['pnl']:,.2f}</td><td>{pct(t['ret'], 2)}</td></tr>")
    chart = svg_lines({k: v for k, v in list(curves.items())[:8]}, labels, "Paper equity, marked at daily closes (start = 1.0x)") if curves else "<p class='note'>No marks yet: the first decision is at the close of " + P["first_decision_close"] + ".</p>"
    return (head + "<div class='tw'><table><thead><tr><th>Strategy</th><th>Status</th><th>Equity</th><th>Return</th><th>Realized P/L</th><th>Unrealized P/L</th><th>Costs paid</th><th>Max DD</th><th>Exposure</th><th>Positions</th><th>Decisions / fills / open orders</th><th>Risk state</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table></div>" + chart +
            "<h3>Recent closed trades</h3><div class='tw'><table><thead><tr><th>Strategy</th><th>Symbol</th><th>Opened</th><th>Closed</th><th>Reason</th><th>P/L</th><th>Return</th></tr></thead><tbody>"
            + ("".join(trades) or "<tr><td colspan=7>No closed trades yet.</td></tr>") + "</tbody></table></div>")


CSS_SERIES = "\n".join(f".s{i}{{stroke:var(--series-{i + 1})}} i.s{i}{{background:var(--series-{i + 1})}}" for i in range(8))
LIGHT = "".join(f"--series-{i + 1}:{c};" for i, c in enumerate(SERIES))
DARK = "".join(f"--series-{i + 1}:{c};" for i, c in enumerate(SERIES_DARK))

PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SharpStack Alpha</title><style>
:root{color-scheme:light;--surface-1:#fff;--surface-2:#f6f6f4;--text-primary:#191919;--text-secondary:#666;--grid:#e6e6e6;--good:#008a17;--bad:#c62828;""" + LIGHT + """}
@media (prefers-color-scheme: dark){:root{color-scheme:dark;--surface-1:#191919;--surface-2:#222;--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#333;--good:#0aac23;--bad:#eb6263;""" + DARK + """}}
body{font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--surface-1);color:var(--text-primary);margin:0;padding:24px;max-width:1280px;margin:auto}
h1{margin:0 0 4px}h2{margin-top:32px;font-size:18px}.sub,.note,small{color:var(--text-secondary)}
.kpis{display:flex;gap:12px;flex-wrap:wrap;margin-top:12px}.kpi{background:var(--surface-2);border-radius:8px;padding:10px 14px;min-width:150px;display:flex;flex-direction:column}
.kpi span{color:var(--text-secondary);font-size:12px}.kpi b{font-size:20px}.good{color:var(--good)}.bad{color:var(--bad)}
.tw{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:6px 8px;border-bottom:1px solid var(--grid);text-align:right;vertical-align:top}
th:first-child,td:first-child,td:last-child,th:last-child{text-align:left}tr.bm td{color:var(--text-secondary)}td small{overflow-wrap:anywhere;display:inline-block;max-width:220px}tr.rej b{color:var(--bad)}tr.ok b{color:var(--good)}
figure.viz{margin:20px 0;position:relative}figcaption{font-weight:600;margin-bottom:4px}.chart{width:100%;height:auto}
.grid{stroke:var(--grid);stroke-width:1}.axis{fill:var(--text-secondary);font-size:11px}.dl{fill:var(--text-primary);font-size:11px}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--text-secondary)}.sw{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:5px;vertical-align:middle}
.xh{stroke:var(--text-secondary);stroke-width:1}.tip{position:absolute;background:var(--surface-2);border:1px solid var(--grid);border-radius:6px;padding:6px 8px;font-size:12px;pointer-events:none;white-space:nowrap}
""" + CSS_SERIES + """
</style></head><body>{{BODY}}
<script>
document.querySelectorAll('figure.viz').forEach(fig=>{
 const d=JSON.parse(fig.dataset.chart), svg=fig.querySelector('svg'), hit=fig.querySelector('.hit'), xh=fig.querySelector('.xh'), tip=fig.querySelector('.tip');
 const fmt=v=>v==null?'n/a':(d.fmt==='x'?v.toFixed(3)+'x':(v*100).toFixed(1)+'%');
 hit.addEventListener('mousemove',e=>{const r=svg.getBoundingClientRect(), sx=d.w/r.width, x=(e.clientX-r.left)*sx;
  const i=Math.max(0,Math.min(d.n-1,Math.round((x-d.pl)/(d.w-d.pl-d.pr)*(d.n-1)))), px=d.pl+(d.w-d.pl-d.pr)*i/Math.max(1,d.n-1);
  xh.setAttribute('x1',px);xh.setAttribute('x2',px);xh.setAttribute('visibility','visible');
  tip.hidden=false;tip.innerHTML='<b>'+(d.labels[i]||'')+'</b><br>'+Object.entries(d.series).map(([k,s])=>k+': '+fmt(s[i])).join('<br>');
  tip.style.left=Math.min(r.width-180,(e.clientX-r.left)+12)+'px';tip.style.top='40px';});
 hit.addEventListener('mouseleave',()=>{tip.hidden=true;xh.setAttribute('visibility','hidden');});
});
</script></body></html>"""

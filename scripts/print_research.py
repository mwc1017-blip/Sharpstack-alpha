"""Print the research verdict table from reports/research.json."""
import json, sys
R = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "reports/research.json"))
print("run", R["run_id"], "latest", R["latest_bar"], "trials", R["trials"], "exp max SR (ann)", round(R["expected_max_sr_null_ann"], 3))
f = lambda x: f"{x:7.2f}"
print(f"{'name':18s}  oosSR  ci_lo  ci_hi   CAGR    MDD    DSR   2xSR  trips   hoSR  hoRet  hoMDD  pick")
for k, v in list(R["families"].items()) + list(R["benchmarks"].items()):
    o, h = v["oos"], v["holdout"]
    print(f"{k:18s}", f(o["sharpe"]), f(o["sharpe_ci95"][0]), f(o["sharpe_ci95"][1]), f(o["cagr"]), f(o["max_drawdown"]),
          f(v.get("dsr", float("nan"))), f(v["oos_2x_cost"]["sharpe"]) if "oos_2x_cost" in v else " " * 7,
          f"{o.get('round_trips', ''):>6}", f(h["sharpe"]), f(h["total_return"]), f(h["max_drawdown"]), v.get("holdout_pick", ""))

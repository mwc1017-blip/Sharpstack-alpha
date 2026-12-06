# Independent cross-check: BTC buy-and-hold over the OOS window straight from the CSV, no engine code.
import csv, json, math
rows = {r["date"]: float(r["close"]) for r in csv.DictReader(open("data/bars_1d/BTCUSDT.csv"))}
ds = sorted(d for d in rows if "2019-12-31" <= d < "2025-12-01")
rets = [rows[ds[i]] / rows[ds[i-1]] - 1 for i in range(1, len(ds))]
m = sum(rets)/len(rets); sd = (sum((x-m)**2 for x in rets)/(len(rets)-1))**.5
g = math.prod(1+r for r in rets)
R = json.load(open("reports/research.json"))["benchmarks"]["bench_btc_hold"]["oos"]
print(f"independent: days={len(rets)} sharpe={m/sd*365**.5:.3f} total={g-1:.3f}")
print(f"engine:      days={R['days']} sharpe={R['sharpe']:.3f} total={R['total_return']:.3f}")

"""One-week entry setups on NIFTY 100 + Midcap 150, judged by first barrier (target 1.5 vol, stop 1 vol, 5 sessions) after NSE costs. Run: python scripts/edge_setups_study.py <folder with NSE index list CSVs>."""
import sys, warnings; warnings.filterwarnings("ignore")
import numpy as np, pandas as pd, yfinance as yf
from app.edge.labels import first_barrier, Barrier
from app.edge.costs import round_trip_cost
from app.edge.scorecard import deflated_sharpe
syms = pd.concat([pd.read_csv(f"{sys.argv[1]}/{f}.csv") for f in ["ind_nifty100list", "ind_niftymidcap150list"]]).Symbol.unique().tolist()
raw = yf.download([s + ".NS" for s in syms] + ["^NSEI"], period="12y", auto_adjust=True, progress=False, threads=True)
C, O, V = raw["Close"], raw["Open"], raw["Volume"]
nifty = C.pop("^NSEI"); O = O.drop(columns="^NSEI"); V = V.drop(columns="^NSEI")
C = C.dropna(axis=1, thresh=1500)
O, V = O[C.columns], V[C.columns]
r = np.log(C).diff(); vol = r.pow(2).ewm(halflife=20, min_periods=20).mean().pow(.5)
ma200 = C.rolling(200).mean(); hi252 = C.rolling(252).max(); vavg = V.rolling(50).mean()
ret5 = C.pct_change(5); ret63 = C.pct_change(63)
rng20 = (C.rolling(20).max() / C.rolling(20).min() - 1); hi20 = C.shift(1).rolling(20).max()
d = C.diff(); up = d.clip(lower=0).ewm(alpha=.5).mean(); dn = (-d.clip(upper=0)).ewm(alpha=.5).mean(); rsi2 = 100 - 100 / (1 + up / dn)
setups = {
 "pullback in uptrend": (ret5.rank(axis=1, pct=True) <= .1) & (C > ma200),
 "52-week-high breakout on volume": (C >= hi252) & (V > 2 * vavg),
 "squeeze breakout": (rng20 <= rng20.rolling(252).quantile(.2)) & (C > hi20),
 "leader dips": (ret63.rank(axis=1, pct=True) >= .9) & (ret5 < -.03),
 "gap up on volume": (O > C.shift(1) * 1.03) & (V > 3 * vavg),
 "oversold in uptrend (RSI2<10)": (rsi2 < 10) & (C > ma200),
}
H = 5; COST = round_trip_cost(brokerage_per_side=0.0005)
Cv, Ov, volv, Nv = C.to_numpy(), O.to_numpy(), vol.to_numpy(), nifty.reindex(C.index).to_numpy()
def trade(i, j):
    if i + 1 + H >= len(C) or not np.isfinite(Ov[i + 1, j]) or not np.isfinite(volv[i, j]): return None
    path = np.concatenate([[Ov[i + 1, j]], Cv[i + 1 : i + 2 + H, j]])
    band = volv[i, j] * np.sqrt(H)
    o = first_barrier(path, target_pct=1.5 * band, stop_pct=1.0 * band, max_sessions=H)
    if o.barrier == Barrier.OPEN: return None
    bench = Nv[i + o.sessions] / Nv[i] - 1 if np.isfinite(Nv[i + o.sessions]) and np.isfinite(Nv[i]) else np.nan
    return o.barrier, o.sessions, o.exit_return - COST, o.exit_return - bench
start = 300; rows = []
rng = np.random.default_rng(0)
base_idx = [(rng.integers(start, len(C) - 10), rng.integers(0, C.shape[1])) for _ in range(30000)]
sets = {"(random day, for comparison)": base_idx}
for name, m in setups.items():
    a = m.to_numpy(); a[:start] = False
    sets[name] = list(zip(*np.nonzero(a)))
split = C.index.get_loc(C.index[C.index >= "2023-01-01"][0])
for name, idx in sets.items():
    res = [(i, trade(i, j)) for i, j in idx]
    res = [(i, t) for i, t in res if t]
    for part, sel in [("2015-22", lambda i: i < split), ("2023-26", lambda i: i >= split)]:
        t = [x for i, x in res if sel(i)]
        if len(t) < 30: rows.append({"setup": name, "period": part, "trades": len(t)}); continue
        net = np.array([x[2] for x in t]); hits = [x for x in t if x[0] == Barrier.TARGET]
        rows.append({"setup": name, "period": part, "trades": len(t), "hit target first": np.mean([x[0] == Barrier.TARGET for x in t]),
            "hit stop first": np.mean([x[0] == Barrier.STOP for x in t]), "avg days to target": np.mean([x[1] for x in hits]) if hits else np.nan,
            "avg net return/trade": np.nanmean(net), "beat NIFTY": np.mean([x[3] > 0 for x in t if np.isfinite(x[3])]),
            "P(real edge, 7 ideas tried)": deflated_sharpe(net, 7, 0.05)})
pd.set_option("display.width", 250); print(f"stocks {C.shape[1]}, days {len(C)}, cost per round trip {COST:.4f}")
print(pd.DataFrame(rows).round(3).to_string(index=False))

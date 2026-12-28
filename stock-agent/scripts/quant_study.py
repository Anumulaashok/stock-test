"""Compares every model after costs. Selection years 2019-2024; --final looks once at 2025-26. Run from stock-agent: python -m scripts.quant_study <price folder> [--final]"""
import sqlite3
import sys

import pandas as pd

from app.quant.features import Prices
from app.quant.links import driver_links
from app.quant.study import Study, summarise

TRIALS = 24 + 7  # 12 models x 2 horizons, plus the 7 setups tried in the one-week study


def load(folder: str) -> tuple[Prices, dict[str, str]]:
    f = {k: pd.read_pickle(f"{folder}/{k}.pkl").astype(float) for k in ("Open", "High", "Low", "Close", "Volume")}
    days = f["Close"]["^NSEI"].notna()
    f = {k: v[days] for k, v in f.items()}
    ind = dict(sqlite3.connect(f"{folder}/ledger_copy.db").execute("select symbol, industry from universe_stocks"))
    cols = [c for c in f["Close"].columns if c in ind and f["Close"][c].notna().sum() > 300]
    pick = lambda k: f[k][cols].where(f[k][cols] > 0)
    return Prices(pick("Open"), pick("High"), pick("Low"), pick("Close"), f["Volume"][cols], f["Open"]["^NSEI"], f["Close"]["^NSEI"], f["Close"][[c for c in f["Close"].columns if c not in ind]]), ind


if __name__ == "__main__":
    folder, final = sys.argv[1], "--final" in sys.argv
    prices, ind = load(folder)
    study = Study(prices, ind, driver_links(list(prices.close.columns), ind))
    print(f"stocks {len(study.cols)}, sessions {len(prices.close)}, tradable now {int(study.mask.iloc[-1].sum())}")
    pd.set_option("display.width", 250)
    for sessions in (5, 20):
        scores, edges = study.run(range(2025, 2027) if final else range(2019, 2025), sessions)
        scores.to_pickle(f"{folder}/scores_{sessions}_{'final' if final else 'select'}.pkl")
        t = summarise(scores, sessions, TRIALS)
        print(f"\n== hold {sessions} sessions, {'FINAL 2025-26' if final else 'selection 2019-24'}; leader links per year {edges}; trial sd {t.attrs['trial_std']:.3f}")
        print(t.round(3).to_string(index=False))

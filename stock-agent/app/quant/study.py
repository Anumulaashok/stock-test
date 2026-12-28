"""Walk-forward study: every model is refitted each year on the past only and judged on the next year after costs."""

import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.linear_model import BayesianRidge, LogisticRegression, Ridge
from sklearn.naive_bayes import GaussianNB
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.edge.costs import round_trip_cost
from app.edge.scorecard import deflated_sharpe, probabilistic_sharpe, spearman
from app.quant.features import Prices, forward_excess, market_features, ranked, residual_returns, stock_features, tradable
from app.quant.ripple import ar_forecast, fit_var, granger_edges, normalised, var_forecast

COST = round_trip_cost(brokerage_per_side=0.0005)
STEP = 5
TRAIN_SESSIONS = 252 * 6
GRAPH_SESSIONS = 252 * 3


@dataclass
class Fold:
    year: int
    scores: pd.DataFrame  # date, symbol, y, one column per model
    edges: int


def _classes(rel: np.ndarray) -> np.ndarray:
    """0 down, 1 flat, 2 up against the day's average; flat is at least as wide as the cost of a trade."""
    band = max(COST, 0.35 * rel.std())
    return np.where(rel > band, 2, np.where(rel < -band, 0, 1))


def _up_minus_down(m, x: np.ndarray) -> np.ndarray:
    p, c = m.predict_proba(x), list(m.classes_)
    return p[:, c.index(2)] - p[:, c.index(0)]


class Study:
    def __init__(self, p: Prices, industries: dict[str, str], links: np.ndarray | None = None) -> None:
        self.p, self.cols = p, list(p.close.columns)
        self.mask = tradable(p)
        ind = pd.Series([industries.get(c, "?") for c in self.cols])
        self.industry = ind.to_numpy()
        self.same = (self.industry[:, None] == self.industry[None, :]) & (self.industry[:, None] != "?")
        self.candidates = self.same | (links if links is not None else np.zeros_like(self.same))
        self.resid = residual_returns(p)
        self.base = {k: ranked(v, self.mask).to_numpy("float32") for k, v in stock_features(p).items()}
        peers = self.resid.where(self.mask)
        for w in (1, 5, 20):
            s = peers.rolling(w).sum().to_numpy()
            ok = np.isfinite(s)
            tot, cnt = np.nan_to_num(s) @ self.same, ok.astype(float) @ self.same
            loo = (tot - np.nan_to_num(s)) / np.where(cnt - ok > 0, cnt - ok, np.nan)
            self.base[f"peers{w}"] = ranked(pd.DataFrame(loo, self.p.close.index, self.cols), self.mask).to_numpy("float32")
        self.market = market_features(p)
        self.sectors = peers.T.groupby(self.industry).mean().T

    def _fold_features(self, train_end: int, sessions: int) -> tuple[dict[str, np.ndarray], np.ndarray, int]:
        window = slice(max(0, train_end - GRAPH_SESSIONS), train_end)
        w = granger_edges(self.resid.iloc[window], self.candidates)
        lead = np.nan_to_num(self.resid.where(self.mask).to_numpy()) @ w.T
        var = var_forecast(self.sectors, fit_var(self.sectors.iloc[window]), sessions)
        train = np.zeros(len(self.resid), bool)
        train[window] = True
        frame = lambda a: pd.DataFrame(a, self.p.close.index, self.cols)
        extra = {
            "granger": frame(np.where(np.abs(w).sum(1) > 0, lead, np.nan)),
            "var_sector": frame(var[self.industry].to_numpy()),
            "ar": ar_forecast(self.resid, train, sessions),
        }
        return {k: ranked(v, self.mask).to_numpy("float32") for k, v in extra.items()}, normalised(np.where(w != 0, 1.0, 0.0) + 0.1 * self.same), int((w != 0).sum())

    def _training_rows(self, train_end: int, sessions: int) -> np.ndarray:
        # a label ending inside the test period would leak it
        return np.arange(train_end - sessions - 1, max(300, train_end - TRAIN_SESSIONS), -STEP)

    def latest(self, sessions: int = 20) -> pd.Series:
        """Naive Bayes scores for the last date, trained exactly as in the study."""
        end = len(self.p.close)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            extra, _, _ = self._fold_features(end, sessions)
        feats, y, mask = self.base | extra, forward_excess(self.p, sessions).to_numpy(), self.mask.to_numpy()
        row = lambda t, keep: np.nan_to_num(np.column_stack([f[t] for f in feats.values()]))[keep]
        xs, cs = [], []
        for t in self._training_rows(end, sessions):
            keep = mask[t] & np.isfinite(y[t])
            xs.append(row(t, keep)); cs.append(y[t][keep] - y[t][keep].mean())
        rel = np.clip(np.concatenate(cs), -0.2, 0.2)
        m = GaussianNB().fit(np.concatenate(xs), _classes(rel))
        keep = mask[-1]
        return pd.Series(_up_minus_down(m, row(end - 1, keep)), index=np.array(self.cols)[keep]).sort_values(ascending=False)

    def fold(self, train_end: int, test_rows: np.ndarray, sessions: int, year: int) -> Fold:
        extra, prop, edges = self._fold_features(train_end, sessions)
        feats = self.base | extra
        names = list(feats)
        y_all = forward_excess(self.p, sessions).to_numpy()
        mask = self.mask.to_numpy()
        train_rows = self._training_rows(train_end, sessions)

        def block(rows):
            xs, gs, ys, ds, ss = [], [], [], [], []
            for t in rows:
                x = np.nan_to_num(np.column_stack([feats[n][t] for n in names]))
                m = mask[t]
                live = prop * m[None, :]
                g = live @ (live @ x)
                keep = m & np.isfinite(y_all[t])
                xs.append(x[keep]); gs.append(g[keep]); ys.append(y_all[t][keep]); ds.append(np.full(keep.sum(), t)); ss.append(np.nonzero(keep)[0])
            return map(np.concatenate, (xs, gs, ys, ds, ss))

        xt, gt, yt, dt, _ = block(train_rows)
        xe, ge, ye, de, se = block(test_rows)
        mk = np.nan_to_num(((self.market - self.market.rolling(750, min_periods=250).mean()) / self.market.rolling(750, min_periods=250).std()).clip(-4, 4).to_numpy())
        day_mean = pd.Series(yt).groupby(dt).transform("mean").to_numpy()
        rel = np.clip(yt - day_mean, -0.2, 0.2)
        cls, up_down = _classes(rel), _up_minus_down
        xm, xme = np.hstack([xt, mk[dt]]), np.hstack([xe, mk[de]])
        boost = dict(max_iter=150, learning_rate=0.04, max_leaf_nodes=15, min_samples_leaf=400, l2_regularization=10.0, random_state=0)
        s: dict[str, np.ndarray] = {}
        i = names.index
        s["momentum (no learning)"] = xe[:, i("mom12_1")]
        s["AR time series"] = xe[:, i("ar")]
        s["VAR sectors"] = xe[:, i("var_sector")]
        s["Granger leaders"] = xe[:, i("granger")]
        s["linear regression (ridge)"] = Ridge(alpha=500).fit(xt, rel).predict(xe)
        s["Bayesian regression"] = BayesianRidge().fit(xt, rel).predict(xe)
        s["naive Bayes"] = up_down(GaussianNB().fit(xt, cls), xe)
        logit = lambda: make_pipeline(StandardScaler(), LogisticRegression(C=0.01, max_iter=300))
        s["logistic regression"] = up_down(logit().fit(xt, cls), xe)
        s["graph convolution"] = up_down(logit().fit(np.hstack([xt, gt]), cls), np.hstack([xe, ge]))
        s["boosted trees (class)"] = up_down(HistGradientBoostingClassifier(**boost).fit(xm, cls), xme)
        s["boosted trees (return)"] = HistGradientBoostingRegressor(**boost).fit(xm, rel).predict(xme)
        out = pd.DataFrame({"date": de, "symbol": se, "y": ye, **s})
        learned = ["linear regression (ridge)", "logistic regression", "graph convolution", "boosted trees (class)", "boosted trees (return)"]
        out["ensemble"] = out.groupby("date")[learned].rank(pct=True).mean(axis=1)
        return Fold(year, out, edges)

    def run(self, years: range, sessions: int, phase: int = 0) -> tuple[pd.DataFrame, dict[int, int]]:
        idx, parts, edges = self.p.close.index, [], {}
        for year in years:
            rows = np.nonzero(idx.year == year)[0]
            rows = rows[rows < len(idx) - sessions]
            if not len(rows):
                continue
            # one phase across years so test periods never overlap
            test = rows[rows % sessions == phase]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                f = self.fold(int(np.nonzero(idx.year == year)[0][0]), test, sessions, year)
            parts.append(f.scores)
            edges[year] = f.edges
        return pd.concat(parts, ignore_index=True), edges


def portfolio(scores: pd.DataFrame, model: str, top: int = 15) -> pd.DataFrame:
    """Equal-weight top picks each period. `vs_nifty` and `vs_all` are after the cost of the names that changed."""
    held: set[int] = set()
    rows = []
    for date, g in scores.dropna(subset=[model]).groupby("date"):
        if len(g) < top * 3:
            continue
        pick = g.nlargest(top, model)
        now = set(pick.symbol)
        cost = COST * len(now - held) / top
        held = now
        rows.append((date, pick.y.mean() - cost, pick.y.mean() - g.y.mean() - cost, (pick.y > 0).mean(), (g.y > 0).mean(), len(now), cost, spearman(g[model].to_numpy(), g.y.to_numpy())))
    return pd.DataFrame(rows, columns=["date", "vs_nifty", "vs_all", "hit", "base", "n", "cost", "ic"])


def summarise(scores: pd.DataFrame, sessions: int, trials: int, trial_std: float | None = None, top: int = 15) -> pd.DataFrame:
    models = [c for c in scores.columns if c not in ("date", "symbol", "y")]
    ports = {m: portfolio(scores, m, top) for m in models}
    sharpe = {m: q.vs_all.mean() / q.vs_all.std() for m, q in ports.items() if len(q) > 5}
    spread = float(np.std(list(sharpe.values()))) if trial_std is None else trial_std
    per_year = 252 / sessions
    rows = [{"model": m, "periods": len(q), "rank IC": q.ic.mean(), "IC t": q.ic.mean() / q.ic.std() * np.sqrt(len(q)),
             "beat NIFTY": q.hit.mean(), "any stock": q.base.mean(), "vs NIFTY/yr": q.vs_nifty.mean() * per_year, "vs all/yr": q.vs_all.mean() * per_year,
             "Sharpe": sharpe[m] * np.sqrt(per_year), "P(skill)": probabilistic_sharpe(q.vs_all.to_numpy()),
             "P(skill|trials)": deflated_sharpe(q.vs_all.to_numpy(), trials, spread), "cost/yr": q.cost.mean() * per_year} for m, q in ports.items() if m in sharpe]
    out = pd.DataFrame(rows)
    out.attrs["trial_std"] = spread
    return out

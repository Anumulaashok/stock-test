"""Render a `StrategyBacktestResult` to Markdown, append the run to the
tuning ledger, and state the verdict (Wave 9, spec sections 6/7).

The verdict is mechanical: net-of-cost strategy Sharpe against both
benchmarks, aggregate and per fold. If the strategy does not clear both
benchmarks, the report says *"no exploitable edge at this horizon with
these features and this cost structure"* -- that is the wave delivering
its finding, not failing. There is no tuning loop here and none should be
added: every extra pass against the same history spends statistical
validity that cannot be earned back (§7).

The ledger lives at `var/ml_forecast/strategy_runs.jsonl` (`var/` is
gitignored -- it is a per-machine run log). The committed artifact is the
Markdown report under `docs/`, which reads the ledger for N.
"""

from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from app.forecasting.ml.strategy.metrics import PerformanceMetrics
from app.forecasting.ml.strategy.runner import StrategyBacktestResult

logger = logging.getLogger(__name__)

LEDGER_PATH = Path("var/ml_forecast/strategy_runs.jsonl")
REPORT_PATH = Path("docs/wave9-strategy-backtest.md")
TUNING_ALARM_THRESHOLD = 20


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:  # noqa: BLE001 - not in a git checkout / git absent
        return "unknown"


def append_ledger(result: StrategyBacktestResult, *, ledger_path: Path = LEDGER_PATH) -> int:
    """Appends one line and returns the total number of configurations
    now recorded against this dataset."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(),
        "config": {
            "scope": result.scope,
            "horizon": result.horizon.value,
            "model": result.model_name,
            "entry_threshold": result.rule.entry_threshold,
            "max_position_weight": result.rule.max_position_weight,
            "rebalance_band": result.sim_config.rebalance_band,
            "cash_floor_fraction": result.sim_config.cash_floor_fraction,
            "starting_capital": result.sim_config.starting_capital,
            "slippage_bps_per_side": result.cost_model.slippage_bps_per_side,
        },
        "headline": {
            "strategy_sharpe": result.strategy.sharpe,
            "strategy_net_return": result.strategy.net_return,
            "benchmark_ticker_sharpe": result.benchmark_ticker.sharpe,
            "benchmark_nifty_sharpe": result.benchmark_nifty.sharpe,
            "cost_drag_fraction": result.strategy.cost_drag_fraction,
            "total_cost_rupees": result.strategy.total_cost_rupees,
        },
    }
    with ledger_path.open("a") as fh:
        fh.write(json.dumps(entry) + "\n")
    return sum(1 for _ in ledger_path.open())


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    if value == float("inf"):
        return "∞"
    return f"{value:.{digits}f}"


def _rupees(value: float | None) -> str:
    return "—" if value is None else f"₹{value:,.0f}"


def _metrics_row(name: str, m: PerformanceMetrics) -> str:
    return (
        f"| {name} | {_pct(m.net_return)} | {_pct(m.cagr)} | {_pct(m.annual_volatility)} "
        f"| {_num(m.sharpe)} | {_num(m.sortino)} | {_num(m.calmar)} | {_pct(m.max_drawdown)} "
        f"| {m.max_drawdown_days or '—'} | {_pct(m.exposure)} | {_num(m.annual_turnover)} "
        f"| {m.n_trades} |"
    )


def _verdict(result: StrategyBacktestResult) -> str:
    s = result.strategy.sharpe
    bt = result.benchmark_ticker.sharpe
    bn = result.benchmark_nifty.sharpe
    beats_ticker = s is not None and bt is not None and s > bt
    beats_nifty = s is not None and bn is not None and s > bn
    per_fold_wins = sum(
        1
        for f in result.folds
        if f.strategy.sharpe is not None
        and f.benchmark_ticker.sharpe is not None
        and f.strategy.sharpe > f.benchmark_ticker.sharpe
    )

    if beats_ticker and beats_nifty:
        headline = (
            f"The strategy's net-of-cost Sharpe ({_num(s)}) exceeded both buy-and-hold the ticker "
            f"basket ({_num(bt)}) and buy-and-hold NIFTY 50 ({_num(bn)}) in aggregate, "
            f"and won {per_fold_wins} of {len(result.folds)} folds against the ticker benchmark."
        )
        tail = (
            "This is a positive aggregate result. Per §7 it is **not** a signal to tune further: "
            "the correct next step, if pursued, is out-of-sample confirmation on a time period held "
            "out from everything above — not a parameter sweep on this history."
        )
    else:
        headline = (
            f"The strategy's net-of-cost Sharpe ({_num(s)}) did **not** clear both benchmarks "
            f"(buy-and-hold ticker basket {_num(bt)}, buy-and-hold NIFTY 50 {_num(bn)}). "
            f"It beat the ticker benchmark in {per_fold_wins} of {len(result.folds)} folds."
        )
        tail = (
            "**Finding: no exploitable edge at this horizon with these features and this cost "
            "structure.** Per §7 this is the wave delivering what it was built to measure. No tuning "
            "pass follows. Pursuing this further means a new hypothesis with a stated economic "
            "rationale, tested on data held out from everything above."
        )
    return f"{headline}\n\n{tail}"


def render_markdown(result: StrategyBacktestResult, *, n_configs: int) -> str:
    r = result
    cm = r.cost_model
    lines: list[str] = []
    lines.append("# Wave 9 — Strategy Backtest & Cost Model")
    lines.append("")
    lines.append(f"_Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} · "
                 f"git `{_git_sha()[:12]}` · scope: {r.scope} · horizon: {r.horizon.value} "
                 f"({_num(r.round_trip_cost_bps, 1)} bps round-trip cost on a typical position)_")
    lines.append("")
    lines.append("## Verdict")
    lines.append("")
    lines.append(_verdict(r))
    lines.append("")
    lines.append(f"> This is configuration **#{n_configs}** evaluated against this dataset.")
    if n_configs > TUNING_ALARM_THRESHOLD:
        lines.append(">")
        lines.append(f"> ⚠️ N > {TUNING_ALARM_THRESHOLD}. With this many attempts some configuration looks "
                     "profitable on any history by chance. Do not draw a conclusion without a fresh, "
                     "held-out time period.")
    lines.append("")

    lines.append("## Setup")
    lines.append("")
    lines.append(f"- **Signal**: `{r.model_name}` walk-forward out-of-sample predicted {r.horizon.value} "
                 "forward return; test-side of `walk_forward_splits` only (invariant S2).")
    lines.append(f"- **Rule**: binary threshold — full weight ({_pct(r.rule.max_position_weight, 0)}) when "
                 f"predicted return > {_pct(r.rule.entry_threshold)}, else flat.")
    lines.append(f"- **Sizing**: fixed-fractional, {_pct(r.sim_config.cash_floor_fraction, 0)} cash floor, "
                 f"rebalance band {_pct(r.sim_config.rebalance_band, 0)} (the turnover control).")
    lines.append(f"- **Fills**: signal known at session *t* close, filled at session *t+1* open (S3). "
                 "No same-bar fill.")
    lines.append(f"- **Costs (NSE delivery, Groww schedule retrieved 2026-09-09)**: brokerage "
                 f"min(₹{cm.brokerage_cap_rupees:.0f}, {_pct(cm.brokerage_rate)}); STT {_pct(cm.stt_buy_rate)} "
                 f"each side; exchange txn {cm.exchange_txn_rate * 100:.5f}%; SEBI {cm.sebi_turnover_rate * 100:.4f}%; "
                 f"IPFT {cm.ipft_rate * 100:.4f}%; stamp {cm.stamp_duty_buy_rate * 100:.3f}% buy-side; GST "
                 f"{_pct(cm.gst_rate, 0)}; DP ₹{cm.dp_charge_rupees:.0f} flat per scrip per sell day; "
                 f"slippage {cm.slippage_bps_per_side:.0f} bps/side.")
    lines.append(f"- **Test window**: {r.test_start.date()} → {r.test_end.date()}.")
    lines.append(f"- **Tickers used** ({len(r.tickers_used)}): {', '.join(r.tickers_used)}.")
    if r.tickers_skipped:
        lines.append(f"- **Skipped**: " + ", ".join(f"{k} ({v})" for k, v in r.tickers_skipped.items()) + ".")
    lines.append("")

    lines.append("## Aggregate — strategy vs mandatory benchmarks")
    lines.append("")
    header = ("| Series | Net return | CAGR | Ann. vol | Sharpe | Sortino | Calmar | Max DD | DD days "
              "| Exposure | Ann. turnover | Trades |")
    sep = "|" + "---|" * 12
    lines.append(header)
    lines.append(sep)
    lines.append(_metrics_row("**Strategy (net of costs)**", r.strategy))
    lines.append(_metrics_row("Buy & hold — ticker basket (net)", r.benchmark_ticker))
    lines.append(_metrics_row("Buy & hold — NIFTY 50 (gross)", r.benchmark_nifty))
    lines.append("")
    lines.append("_NIFTY 50 is shown gross: the index is not directly tradeable and a two-trade hold's "
                 "costs are immaterial (~0.2% round trip). The ticker basket buy & hold pays the full "
                 "cost model on its own (far smaller) trade count._")
    lines.append("")

    lines.append("## Cost attribution (strategy)")
    lines.append("")
    if r.strategy.cost_drag_fraction is not None:
        lines.append(f"Total costs paid: **{_rupees(r.strategy.total_cost_rupees)}** — "
                     f"**{_pct(r.strategy.cost_drag_fraction)} of gross profit** "
                     f"(gross return {_pct(r.strategy.gross_return)} → net {_pct(r.strategy.net_return)}).")
    else:
        cap_pct = r.strategy.total_cost_rupees / r.sim_config.starting_capital
        lines.append(f"Total costs paid: **{_rupees(r.strategy.total_cost_rupees)}** — "
                     f"**{_pct(cap_pct)} of starting capital**. Gross P&L was already negative "
                     f"({_pct(r.strategy.gross_return)}), so costs deepened the loss to "
                     f"{_pct(r.strategy.net_return)} rather than eroding a profit.")
    lines.append("")
    lines.append("| Component | Rupees | Share of cost |")
    lines.append("|---|---|---|")
    comp = r.strategy_result.cost_components
    total = sum(comp.values()) or 1.0
    for key in ("brokerage", "stt", "exchange_txn", "sebi_turnover", "ipft", "stamp_duty", "gst", "dp_charge", "slippage"):
        v = comp.get(key, 0.0)
        lines.append(f"| {key} | {_rupees(v)} | {_pct(v / total)} |")
    lines.append("")

    lines.append("## Per-fold breakdown")
    lines.append("")
    lines.append("_Pooled across every ticker in scope: a fold's trade count is every position opened "
                 "in that fold's test window across all of them. A fold that wins where others lose is "
                 "not a strategy — read the row spread, not just the aggregate._")
    lines.append("")
    lines.append("| Fold | Window | Strat net | Strat Sharpe | B&H ticker Sharpe | NIFTY Sharpe | Strat trades |")
    lines.append("|---|---|---|---|---|---|---|")
    for f in r.folds:
        lines.append(
            f"| {f.fold_index} | {f.start.date()}→{f.end.date()} | {_pct(f.strategy.net_return)} "
            f"| {_num(f.strategy.sharpe)} | {_num(f.benchmark_ticker.sharpe)} | {_num(f.benchmark_nifty.sharpe)} "
            f"| {f.strategy.n_trades} |"
        )
    lines.append("")

    lines.append("## Trade summary (strategy)")
    lines.append("")
    lines.append(f"- Hit rate: {_pct(r.strategy.hit_rate)} · avg win {_rupees(r.strategy.avg_win)} · "
                 f"avg loss {_rupees(r.strategy.avg_loss)} · profit factor {_num(r.strategy.profit_factor)}")
    lines.append(f"- Round-trip cost hurdle on a typical position: **{_num(r.round_trip_cost_bps, 1)} bps** "
                 "— the strategy must clear this per trade before it earns a rupee.")
    lines.append("")
    return "\n".join(lines)


def write_report(result: StrategyBacktestResult, *, n_configs: int, report_path: Path = REPORT_PATH) -> Path:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_markdown(result, n_configs=n_configs))
    logger.info("wave9_strategy_report_written path=%s n_configs=%d", report_path, n_configs)
    return report_path

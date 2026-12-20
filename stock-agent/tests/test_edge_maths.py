import math

import numpy as np
import pandas as pd
import pytest

from app.edge.costs import round_trip_cost
from app.edge.labels import Barrier, excess_return, first_barrier
from app.edge.ranges import conformal_multiplier, ewma_volatility, price_range
from app.edge.scorecard import deflated_sharpe, probabilistic_sharpe, score_days, spearman
from app.edge.sizing import position_fraction


def test_excess_return_is_judged_against_the_benchmark_and_unknown_at_the_end():
    close = pd.DataFrame({"A": [100, 110, 121.0], "B": [100, 100, 100.0]})
    bench = pd.Series([100, 105, 110.25])
    ex = excess_return(close, bench, 1)
    assert ex.loc[0, "A"] == pytest.approx(0.05)
    assert ex.loc[0, "B"] == pytest.approx(-0.05)
    assert ex.iloc[-1].isna().all()


def test_first_barrier_reports_which_was_hit_first_and_how_fast():
    up = np.array([100, 101, 104, 90.0])
    assert first_barrier(up, target_pct=0.03, stop_pct=0.05, max_sessions=5) == first_barrier(up[:3], target_pct=0.03, stop_pct=0.05, max_sessions=5)
    hit = first_barrier(up, target_pct=0.03, stop_pct=0.05, max_sessions=5)
    assert (hit.barrier, hit.sessions) == (Barrier.TARGET, 2)
    down = first_barrier(np.array([100, 99, 94.0, 120]), target_pct=0.1, stop_pct=0.05, max_sessions=5)
    assert (down.barrier, down.sessions) == (Barrier.STOP, 2)
    flat = first_barrier(np.array([100, 101, 100, 102.0]), target_pct=0.1, stop_pct=0.1, max_sessions=3)
    assert flat.barrier == Barrier.TIME and flat.exit_return == pytest.approx(0.02)


def test_first_barrier_does_not_call_an_unfinished_trade_a_loss():
    assert first_barrier(np.array([100, 101.0]), target_pct=0.1, stop_pct=0.1, max_sessions=5).barrier == Barrier.OPEN
    assert first_barrier(np.array([100.0]), target_pct=0.1, stop_pct=0.1, max_sessions=5).barrier == Barrier.OPEN
    assert first_barrier(np.array([np.nan, 1.0]), target_pct=0.1, stop_pct=0.1, max_sessions=1).barrier == Barrier.OPEN
    with pytest.raises(ValueError):
        first_barrier(np.array([100, 101.0]), target_pct=0, stop_pct=0.1, max_sessions=1)


def test_conformal_multiplier_gives_the_promised_coverage_on_fresh_data():
    rng = np.random.default_rng(7)
    fit = np.abs(rng.standard_t(4, 2000))
    m = conformal_multiplier(fit, 0.8)
    fresh = np.abs(rng.standard_t(4, 20000))
    assert (fresh <= m).mean() == pytest.approx(0.8, abs=0.02)


def test_conformal_multiplier_refuses_to_promise_with_too_few_calls():
    assert conformal_multiplier(np.ones(10), 0.8) is None
    assert conformal_multiplier(np.array([np.nan] * 50), 0.8) is None
    with pytest.raises(ValueError):
        conformal_multiplier(np.ones(50), 1.0)


def test_price_range_is_positive_and_wider_above_than_below():
    lo, hi = price_range(100, 0.02, 25, 1.28)
    assert 0 < lo < 100 < hi
    assert hi - 100 > 100 - lo
    assert price_range(100, 0.02, 1, 3)[0] > 0


def test_ewma_volatility_tracks_a_known_volatility():
    r = pd.Series(np.random.default_rng(1).normal(0, 0.02, 3000))
    assert ewma_volatility(r).iloc[-500:].mean() == pytest.approx(0.02, rel=0.1)
    assert ewma_volatility(r).iloc[:5].isna().all()


def test_round_trip_cost_matches_nse_delivery_charges():
    c = round_trip_cost(slippage_per_side=0)
    assert c == pytest.approx(0.002 + 0.00015 + 2 * (0.0000297 + 1e-6) * 1.18, rel=1e-6)
    assert round_trip_cost(brokerage_per_side=0.001) > c


def test_scorecard_sees_skill_only_when_picks_beat_the_base_rate():
    rng = np.random.default_rng(3)
    skilled, random_ = [], []
    for _ in range(200):
        y = rng.normal(0, 0.05, 30)
        skilled.append((y + rng.normal(0, 0.05, 30), y))
        random_.append((rng.normal(0, 1, 30), y))
    s, r = score_days(skilled, cost=0.003), score_days(random_, cost=0.003)
    assert s.rank_ic > 0.5 and s.hit_rate > s.base_rate + 0.2 and s.excess_after_costs > 0
    assert abs(r.rank_ic) < 0.05 and abs(r.hit_rate - r.base_rate) < 0.05 and r.excess_after_costs < 0


def test_scorecard_skips_days_with_too_few_stocks():
    assert score_days([(np.array([1.0, 2]), np.array([0.1, 0.2]))]).days == 0
    assert spearman(np.array([1.0, 1, 1, 1, 1]), np.arange(5.0)) is None


def test_deflated_sharpe_is_harsher_the_more_ideas_were_tried():
    r = np.random.default_rng(5).normal(0.002, 0.01, 250)
    one = deflated_sharpe(r, 1, 0.05)
    many = deflated_sharpe(r, 100, 0.05)
    assert one == pytest.approx(probabilistic_sharpe(r))
    assert many < one
    assert probabilistic_sharpe(np.zeros(50)) is None


def test_position_size_is_zero_without_an_edge_and_capped_with_one():
    assert position_fraction(0.4, 0.05, 0.05) == 0
    assert 0 < position_fraction(0.6, 0.05, 0.05) <= 0.1
    assert position_fraction(0.99, 0.5, 0.01) == 0.1
    with pytest.raises(ValueError):
        position_fraction(1.5, 0.05, 0.05)

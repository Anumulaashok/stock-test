"""IndianEquityCostModel — component-level checks against the Groww
delivery schedule retrieved 2026-09-09, plus the edge cases the module
has to get right (zero notional, the flat DP charge dominating a small
position, GST base excluding STT/stamp)."""

import pytest

from app.forecasting.ml.strategy.costs import IndianEquityCostModel


@pytest.fixture
def model() -> IndianEquityCostModel:
    return IndianEquityCostModel()


def test_buy_components_on_one_lakh(model: IndianEquityCostModel) -> None:
    bd = model.buy_cost(100_000)
    assert bd.brokerage == pytest.approx(20.0)  # capped, not 0.1% = 100
    assert bd.stt == pytest.approx(100.0)  # 0.1% each side, delivery
    assert bd.exchange_txn == pytest.approx(2.97)
    assert bd.sebi_turnover == pytest.approx(0.10)
    assert bd.ipft == pytest.approx(0.10)
    assert bd.stamp_duty == pytest.approx(15.0)  # 0.015% buy side only
    assert bd.dp_charge == 0.0  # never on the buy
    assert bd.slippage == pytest.approx(50.0)  # 5 bps
    assert bd.gst == pytest.approx(0.18 * (20.0 + 2.97 + 0.10 + 0.10))


def test_sell_has_dp_and_no_stamp(model: IndianEquityCostModel) -> None:
    bd = model.sell_cost(100_000)
    assert bd.stamp_duty == 0.0
    assert bd.dp_charge == pytest.approx(20.0)
    assert bd.gst == pytest.approx(0.18 * (20.0 + 2.97 + 0.10 + 0.10 + 20.0))  # DP is in the GST base


def test_gst_never_applies_to_stt_or_stamp(model: IndianEquityCostModel) -> None:
    bd = model.buy_cost(1_000_000)
    taxed = bd.brokerage + bd.exchange_txn + bd.sebi_turnover + bd.ipft
    assert bd.gst == pytest.approx(0.18 * taxed)
    assert bd.gst < bd.stt  # sanity: GST base excludes the big STT line


def test_zero_and_negative_notional_are_free(model: IndianEquityCostModel) -> None:
    for n in (0.0, -5.0):
        assert model.buy_cost(n).total == 0.0
        assert model.sell_cost(n).total == 0.0
    assert model.estimate_round_trip_bps(0.0) == 0.0


def test_second_sell_same_day_skips_dp_charge(model: IndianEquityCostModel) -> None:
    first = model.sell_cost(50_000, dp_charge_applies=True)
    second = model.sell_cost(50_000, dp_charge_applies=False)
    assert first.dp_charge == pytest.approx(20.0)
    assert second.dp_charge == 0.0


def test_flat_dp_charge_dominates_a_small_exit(model: IndianEquityCostModel) -> None:
    small = model.estimate_round_trip_bps(10_000)
    large = model.estimate_round_trip_bps(1_000_000)
    assert small > large  # the flat lines (DP, brokerage floor) hurt small positions more
    # ~0.79% on Rs 10k vs ~0.33% on Rs 10L
    assert small == pytest.approx(79.4, abs=1.0)
    assert large == pytest.approx(33.0, abs=1.0)


def test_brokerage_floor_applies_to_tiny_orders(model: IndianEquityCostModel) -> None:
    assert model.buy_cost(1_000).brokerage == pytest.approx(5.0)  # 0.1% = Re 1, floored at Rs 5


def test_round_trip_bps_matches_sum_of_both_sides(model: IndianEquityCostModel) -> None:
    notional = 250_000
    expected = (model.buy_cost(notional).total + model.sell_cost(notional).total) / notional * 10_000
    assert model.estimate_round_trip_bps(notional) == pytest.approx(expected)

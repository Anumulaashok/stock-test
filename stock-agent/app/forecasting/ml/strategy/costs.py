"""Realistic transaction-cost model for NSE equity *delivery* trades
(Wave 9, spec section 4).

Every rate below was read from Groww's published schedule on
**2026-09-09** (`groww.in/pricing` plus the "charge for buy order
(delivery)" / "different charges in the report" help pages). The STT
delivery rate was cross-checked against cleartax.in and Zerodha's charges
documentation because Groww's own pricing table renders an intraday
sell-side figure (0.025%) next to the delivery one; the delivery rate is
**0.1% on both buy and sell turnover** and that is what is used here.
These rates move with Union budgets and SEBI circulars -- re-verify before
trusting a run dated much later than the retrieval date above.

Segment is NSE equity delivery only (Wave 9 invariant S7): the ML
horizons are 10-252 sessions, so nothing here is intraday and there is no
intraday brokerage/STT branch. There is deliberately no "gross" mode and
no flag to disable costs (S4) -- callers that want the pre-cost figure
read `gross_return` off the simulator result, they do not turn the model
off.

Market impact is *not* modelled: at retail size it is not the binding
constraint and a fabricated impact curve is worse than an honest
constant. Slippage is a single configurable spread cost applied to the
fill price (§4).
"""

from __future__ import annotations

from dataclasses import dataclass

# NSE equity delivery, retrieved 2026-09-09 (see module docstring).
_BROKERAGE_RATE = 0.001  # lower of this or the cap, per executed order
_BROKERAGE_CAP_RUPEES = 20.0
_BROKERAGE_FLOOR_RUPEES = 5.0
_STT_BUY_RATE = 0.001
_STT_SELL_RATE = 0.001
_EXCHANGE_TXN_RATE = 0.0000297  # NSE 0.00297%
_SEBI_TURNOVER_RATE = 0.000001  # 0.0001% == Rs 10 / crore
_IPFT_RATE = 0.000001  # NSE investor protection fund trust, 0.0001%
_STAMP_DUTY_BUY_RATE = 0.00015  # 0.015%, buy side only
_GST_RATE = 0.18  # on brokerage + txn + SEBI + IPFT + DP charge, never on STT / stamp duty
_DP_CHARGE_RUPEES = 20.0  # flat per scrip per sell day: Rs 3.5 depository + Rs 16.5 Groww
_SLIPPAGE_BPS_PER_SIDE = 5.0  # liquid large-cap default; widen outside NIFTY 100


@dataclass(frozen=True)
class CostBreakdown:
    """Every component of one fill, in rupees, itemised so the report can
    attribute cost drag line by line (§5). `slippage` is the rupee value
    of the spread cost that was applied to the fill price -- it is not a
    fee paid to anyone, but it is a real cost of trading and is counted
    in `total`."""

    side: str  # "buy" | "sell"
    notional: float
    brokerage: float
    stt: float
    exchange_txn: float
    sebi_turnover: float
    ipft: float
    stamp_duty: float
    gst: float
    dp_charge: float
    slippage: float

    @property
    def total(self) -> float:
        return (
            self.brokerage
            + self.stt
            + self.exchange_txn
            + self.sebi_turnover
            + self.ipft
            + self.stamp_duty
            + self.gst
            + self.dp_charge
            + self.slippage
        )

    @property
    def statutory(self) -> float:
        """Everything that is not brokerage or slippage -- the part a
        zero-brokerage broker does not remove."""
        return self.total - self.brokerage - self.slippage


@dataclass(frozen=True)
class IndianEquityCostModel:
    brokerage_rate: float = _BROKERAGE_RATE
    brokerage_cap_rupees: float = _BROKERAGE_CAP_RUPEES
    brokerage_floor_rupees: float = _BROKERAGE_FLOOR_RUPEES
    stt_buy_rate: float = _STT_BUY_RATE
    stt_sell_rate: float = _STT_SELL_RATE
    exchange_txn_rate: float = _EXCHANGE_TXN_RATE
    sebi_turnover_rate: float = _SEBI_TURNOVER_RATE
    ipft_rate: float = _IPFT_RATE
    stamp_duty_buy_rate: float = _STAMP_DUTY_BUY_RATE
    gst_rate: float = _GST_RATE
    dp_charge_rupees: float = _DP_CHARGE_RUPEES
    slippage_bps_per_side: float = _SLIPPAGE_BPS_PER_SIDE

    def _brokerage(self, notional: float) -> float:
        pct = self.brokerage_rate * notional
        charged = min(pct, self.brokerage_cap_rupees)
        return max(charged, self.brokerage_floor_rupees) if notional > 0 else 0.0

    def _slippage(self, notional: float) -> float:
        return notional * self.slippage_bps_per_side / 10_000.0

    def buy_cost(self, notional: float) -> CostBreakdown:
        if notional <= 0:
            return _zero_breakdown("buy")
        brokerage = self._brokerage(notional)
        exchange_txn = notional * self.exchange_txn_rate
        sebi = notional * self.sebi_turnover_rate
        ipft = notional * self.ipft_rate
        gst = self.gst_rate * (brokerage + exchange_txn + sebi + ipft)
        return CostBreakdown(
            side="buy",
            notional=notional,
            brokerage=brokerage,
            stt=notional * self.stt_buy_rate,
            exchange_txn=exchange_txn,
            sebi_turnover=sebi,
            ipft=ipft,
            stamp_duty=notional * self.stamp_duty_buy_rate,
            gst=gst,
            dp_charge=0.0,
            slippage=self._slippage(notional),
        )

    def sell_cost(self, notional: float, *, dp_charge_applies: bool = True) -> CostBreakdown:
        """`dp_charge_applies` is per scrip per *sell day* -- the caller
        passes False for the second and later sells of the same ticker on
        the same session so the flat fee is not double-counted."""
        if notional <= 0:
            return _zero_breakdown("sell")
        brokerage = self._brokerage(notional)
        exchange_txn = notional * self.exchange_txn_rate
        sebi = notional * self.sebi_turnover_rate
        ipft = notional * self.ipft_rate
        dp_charge = self.dp_charge_rupees if dp_charge_applies else 0.0
        gst = self.gst_rate * (brokerage + exchange_txn + sebi + ipft + dp_charge)
        return CostBreakdown(
            side="sell",
            notional=notional,
            brokerage=brokerage,
            stt=notional * self.stt_sell_rate,
            exchange_txn=exchange_txn,
            sebi_turnover=sebi,
            ipft=ipft,
            stamp_duty=0.0,
            gst=gst,
            dp_charge=dp_charge,
            slippage=self._slippage(notional),
        )

    def estimate_round_trip_bps(self, notional: float) -> float:
        """One number for the report: the cost, in basis points of the
        entry notional, of buying and then selling a position of this
        size -- what the strategy has to clear per trade before it makes
        a rupee. Assumes the sell side pays the DP charge once."""
        if notional <= 0:
            return 0.0
        total = self.buy_cost(notional).total + self.sell_cost(notional).total
        return total / notional * 10_000.0


def _zero_breakdown(side: str) -> CostBreakdown:
    return CostBreakdown(side, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

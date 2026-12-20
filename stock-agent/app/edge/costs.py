"""Round-trip cost of a delivery (cash) trade on NSE, as a fraction of
the traded value. Each component is listed so a change in one rate is a
one-line edit. Rates as published for equity delivery: STT 0.1% on buy
and sell, NSE transaction charge 0.00297% per side, SEBI fee ₹10 per
crore per side, stamp duty 0.015% on buy, GST 18% on brokerage plus
transaction and SEBI charges. Brokerage is a parameter because it
differs by broker; slippage covers the gap between the quoted and the
filled price."""

STT = 0.001
NSE_TXN = 0.0000297
SEBI = 10 / 1e7
STAMP_BUY = 0.00015
GST = 0.18


def round_trip_cost(*, brokerage_per_side: float = 0.0, slippage_per_side: float = 0.0005) -> float:
    per_side_fees = NSE_TXN + SEBI + brokerage_per_side
    return 2 * STT + STAMP_BUY + 2 * per_side_fees * (1 + GST) + 2 * slippage_per_side

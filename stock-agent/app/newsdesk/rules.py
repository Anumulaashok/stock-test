"""Reading a headline without a model: which drivers it moves, and
whether news about a named company is good or bad for it. Deliberately
conservative: an unclear item gives no signal rather than a guess."""

import re
from dataclasses import dataclass

_UP = r"(rise|rises|rising|rose|jump|jumps|jumped|surge|surges|surged|soar|soars|soared|spike|spikes|climb|climbs|hike|hikes|hiked|higher|rally|rallies|gain|gains|up\b|increase|increases|record high|strengthen|strengthens|\bhigh\b|\bpeak\b)"
_DOWN = r"(fall|falls|fell|drop|drops|dropped|slump|slumps|plunge|plunges|slide|slides|decline|declines|cut|cuts|lower|eases|eased|ease|tumble|tumbles|down\b|weakens|weaken|decrease|decreases|\blow\b)"

# driver -> words that name it; the direction comes from the movement word near it
_DRIVER_WORDS = {
    "crude_oil": r"(crude|brent|oil price|opec)",
    "natural_gas": r"(natural gas|lng price|gas price)",
    "interest_rates": r"(repo rate|interest rate|rbi policy|rate hike|rate cut|monetary policy)",
    "monsoon": r"(monsoon|rainfall|kharif|rabi sowing)",
    "steel_price": r"(steel price|hrc price|steel prices)",
    "coal_price": r"(coal price|coal prices)",
    "gold_price": r"(gold price|gold prices|gold hits|gold rate)",
    "copper_aluminium": r"(copper|aluminium|aluminum)",
    "govt_capex": r"(capex|infrastructure spending|budget allocation|national highway|infra push)",
    "defence_orders": r"(defence order|defense order|ministry of defence|mod order)",
    "us_tech_demand": r"(us tech spending|it spending|tech layoffs|deal wins)",
}
_RUPEE = r"(rupee)"

_POSITIVE = r"(wins|bags|secures|bagged|won|order worth|order of|record profit|profit (rises|jumps|surges|up)|net profit (rises|jumps|up)|beats estimates|upgrade|upgraded|approval|approves|nod|buyback|bonus issue|dividend|acquires|expansion|capacity addition|launches|raises guidance|strong quarter|revenue (rises|jumps|up))"
_NEGATIVE = r"(loss widens|net loss|profit (falls|drops|declines|down|slumps)|misses estimates|downgrade|downgraded|probe|raid|penalty|fine of|fraud|resigns|resignation|warning letter|import alert|recall|default|insolvency|plant shutdown|fire at|strike|lowers guidance|weak quarter|revenue (falls|drops|declines))"


@dataclass(frozen=True)
class DriverMove:
    driver: str
    direction: int


def _direction_near(text: str, start: int, end: int) -> int:
    """The movement word closest to the driver decides: in "crude surges
    after OPEC cut", "surges" describes crude and "cut" describes OPEC."""
    lo = max(0, start - 60)
    window = text[lo : end + 80]
    centre = (start + end) / 2 - lo
    best: tuple[float, int] | None = None
    for pattern, sign in ((_UP, +1), (_DOWN, -1)):
        for m in re.finditer(pattern, window, re.I):
            distance = abs((m.start() + m.end()) / 2 - centre)
            if best is None or distance < best[0]:
                best = (distance, sign)
    return best[1] if best else 0


def driver_moves(text: str) -> list[DriverMove]:
    moves = []
    for driver, words in _DRIVER_WORDS.items():
        m = re.search(words, text, re.I)
        # "Vedanta Aluminium shares" is a company's share price, not the metal's
        if m and re.match(r"[\w\s]{0,12}\b(shares?|stocks?|ltd|limited)\b", text[m.end():], re.I):
            m = None
        if m:
            d = _direction_near(text, m.start(), m.end())
            # "rate cut" names its own direction
            if driver == "interest_rates" and re.search(r"rate cut", text, re.I):
                d = -1
            elif driver == "interest_rates" and re.search(r"rate hike", text, re.I):
                d = +1
            if d:
                moves.append(DriverMove(driver, d))
    m = re.search(_RUPEE, text, re.I)
    if m:
        # a weaker rupee is the dollar rising against it
        window = text[max(0, m.start() - 60) : m.end() + 80]
        if re.search(r"(weak|falls|fell|slips|slumps|record low|depreciat|plunge)", window, re.I):
            moves.append(DriverMove("usd_inr", +1))
        elif re.search(r"(strong|gains|rises|rose|appreciat|recovers)", window, re.I):
            moves.append(DriverMove("usd_inr", -1))
    return moves


_OPINION = r"(stocks? to buy|buy,? sell or hold|top \d+ stocks|stock picks?|stocks? to watch|technical picks?|should you (buy|sell)|target price|stop loss|check comparison|ask profit|multibagger|which (stock|share) (wins|to buy)|next week|in focus|things to watch|key factors|what to expect|market outlook|record date|upcoming dividend|ex-dividend|ex-date)"


def is_opinion(text: str) -> bool:
    """Tips, recommendation lists and comparisons carry views, not new facts."""
    return bool(re.search(_OPINION, text, re.I))


def company_polarity(text: str) -> int:
    pos = bool(re.search(_POSITIVE, text, re.I))
    neg = bool(re.search(_NEGATIVE, text, re.I))
    if pos and not neg:
        return +1
    if neg and not pos:
        return -1
    return 0

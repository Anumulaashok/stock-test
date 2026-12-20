"""The followed stocks and how news names them."""

import csv
import io
import re
from dataclasses import dataclass

# only legal suffixes: words like "India" are part of names such as "State Bank of India"
_SUFFIX = re.compile(r"\b(ltd|limited|corporation|corp|company|co|inc)\b\.?", re.I)
# words too common to identify one company on their own
_AMBIGUOUS = {"bank", "power", "india", "steel", "finance", "capital", "energy", "motors", "infra", "bharat", "national", "state", "general", "united", "global"}


@dataclass(frozen=True)
class Stock:
    symbol: str
    name: str
    industry: str
    isin: str | None
    index_name: str


def parse_index_csv(body: bytes, index_name: str) -> list[Stock]:
    rows = csv.DictReader(io.StringIO(body.decode("utf-8-sig", errors="replace")))
    out = []
    for r in rows:
        symbol = (r.get("Symbol") or "").strip().upper()
        name = (r.get("Company Name") or "").strip()
        if symbol and name:
            out.append(Stock(symbol, name, (r.get("Industry") or "").strip(), (r.get("ISIN Code") or "").strip() or None, index_name))
    return out


def short_name(name: str) -> str:
    return re.sub(r"\s+", " ", _SUFFIX.sub(" ", name.replace("&", " and "))).strip(" .,").lower()


_SHORTER = {"pharmaceuticals": "pharma", "pharmaceutical": "pharma", "technologies": "tech", "laboratories": "labs", "industries": ""}


def aliases(short: str) -> set[str]:
    """How headlines shorten a name: "sun pharmaceutical industries" is
    "sun pharma"; "dr. reddy's laboratories" is "dr. reddy's labs". A
    shortened form must keep at least two words to stay specific."""
    words = [_SHORTER.get(w, w) for w in short.split()]
    words = [w for w in words if w]
    out = set()
    if len(words) >= 2 and words != short.split():
        out.add(" ".join(words))
    return out


class Mentions:
    """Finds which followed stocks a text names: by full short name
    ("tata consultancy services"), or by symbol written in capitals
    ("TCS"). A one-word name counts only when it is distinctive."""

    def __init__(self, stocks: list[Stock]) -> None:
        self._patterns: list[tuple[re.Pattern, str]] = []
        for s in stocks:
            short = short_name(s.name)
            words = short.split()
            if len(words) >= 2 or (len(words) == 1 and len(words[0]) >= 5 and words[0] not in _AMBIGUOUS):
                self._patterns.append((re.compile(rf"\b{re.escape(short)}\b", re.I), s.symbol))
            for alias in aliases(short):
                self._patterns.append((re.compile(rf"\b{re.escape(alias)}\b", re.I), s.symbol))
            if len(s.symbol) >= 3 and s.symbol.isalpha():
                # long symbols are usually the brand ("IndiGo"), so any case counts
                flags = re.I if len(s.symbol) >= 5 and s.symbol.lower() not in _AMBIGUOUS else 0
                self._patterns.append((re.compile(rf"\b{re.escape(s.symbol)}\b", flags), s.symbol))

    def find(self, text: str) -> set[str]:
        return {symbol for pattern, symbol in self._patterns if pattern.search(text)}

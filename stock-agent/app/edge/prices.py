"""Prices the signal agents need, from yfinance (free, NSE via `.NS`).
yfinance is blocking, so each call runs in a worker thread. Any failure
becomes None or an empty frame: a missing price is reported as missing,
never filled in."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Protocol

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

BENCHMARK = "^NSEI"


def yahoo(symbol: str) -> str:
    return symbol if symbol.startswith("^") or symbol.endswith(".NS") else f"{symbol}.NS"


class PriceFeed(Protocol):
    async def daily_closes(self, symbols: list[str], start: datetime) -> pd.DataFrame: ...
    async def last_price(self, symbol: str) -> float | None: ...
    async def price_at(self, symbol: str, when: datetime) -> float | None: ...
    async def trading_now(self) -> bool: ...


class YFinancePrices:
    async def daily_closes(self, symbols: list[str], start: datetime) -> pd.DataFrame:
        """Adjusted closes, one column per symbol (benchmark included when
        asked for), indexed by trading date."""
        if not symbols:
            return pd.DataFrame()

        def load() -> pd.DataFrame:
            raw = yf.download([yahoo(s) for s in symbols], start=start.date().isoformat(), auto_adjust=True, progress=False, threads=True)
            closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(columns={"Close": yahoo(symbols[0])})
            closes.columns = [c.removesuffix(".NS") for c in closes.columns]
            return closes

        try:
            return await asyncio.to_thread(load)
        except Exception:
            logger.warning("prices_daily_failed symbols=%d", len(symbols), exc_info=True)
            return pd.DataFrame()

    async def _intraday(self, symbol: str, period: str, interval: str) -> pd.Series:
        def load() -> pd.Series:
            df = yf.Ticker(yahoo(symbol)).history(period=period, interval=interval, auto_adjust=True)
            return df["Close"].dropna() if not df.empty else pd.Series(dtype=float)

        try:
            return await asyncio.to_thread(load)
        except Exception:
            logger.warning("prices_intraday_failed symbol=%s", symbol, exc_info=True)
            return pd.Series(dtype=float)

    async def last_price(self, symbol: str) -> float | None:
        s = await self._intraday(symbol, "5d", "1m")
        return float(s.iloc[-1]) if len(s) else None

    async def trading_now(self) -> bool:
        """NIFTY has traded in the last 20 minutes: true only in a real session, so holidays need no calendar."""
        s = await self._intraday(BENCHMARK, "1d", "1m")
        return bool(len(s)) and datetime.now(timezone.utc) - s.index[-1].tz_convert("UTC") <= timedelta(minutes=20)

    async def price_at(self, symbol: str, when: datetime) -> float | None:
        """The last traded price at or before `when`. Minute bars exist
        only for the last week; older or out-of-hours times use the last
        bar before them, and anything outside the data is None."""
        if datetime.now(timezone.utc) - when > timedelta(days=6):
            return None
        s = await self._intraday(symbol, "7d", "1m")
        if not len(s):
            return None
        s.index = s.index.tz_convert("UTC")
        before = s[s.index <= when]
        return float(before.iloc[-1]) if len(before) else None

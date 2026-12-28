"""The monthly list from the ranking model. The heavy work runs in a process of its own, so the API stays quick."""

import asyncio
import json
import logging
import sys
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ModelPickRow, UniverseStockRow
from app.edge.prices import BENCHMARK, PriceFeed
from app.models.signals import ListResult, ModelPick, ModelPicks

logger = logging.getLogger(__name__)
HOLD = 20
TOP = 15
RENEW = timedelta(days=28)
NOTE = ("On probation. In the 2025-26 test this list beat the average share by about 11% a year after costs, but a plain "
        "12-month momentum list did better and it swings about twice as much as the market. Among the biggest shares it lost "
        "ground in 2025. The test knew only companies still in the index today, which makes every figure look better.")


def compute(industries: dict[str, str]) -> dict:
    import pandas as pd
    import yfinance as yf

    from app.quant.features import INDIA_DRIVERS, LATE_DRIVERS, Prices
    from app.quant.links import driver_links
    from app.quant.study import Study

    names = [f"{s}.NS" for s in industries] + ["^NSEI", *INDIA_DRIVERS, *LATE_DRIVERS]
    start = (datetime.now(timezone.utc) - timedelta(days=365 * 9)).date().isoformat()
    parts = []
    for i in range(0, len(names), 60):
        parts.append(yf.download(names[i : i + 60], start=start, auto_adjust=True, progress=False, threads=8))
        time.sleep(1)
    raw = pd.concat(parts, axis=1).sort_index()
    f = {k: raw[k].rename(columns=lambda c: c.removesuffix(".NS")).astype(float) for k in ("Open", "High", "Low", "Close", "Volume")}
    # today's bar is unfinished until the close, and the study only ever used finished days
    today = pd.Timestamp((datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date())
    days = f["Close"]["^NSEI"].notna() & (raw.index.tz_localize(None) < today)
    f = {k: v[days] for k, v in f.items()}
    cols = [c for c in industries if c in f["Close"] and f["Close"][c].notna().sum() > 300]
    if len(cols) < 0.8 * len(industries):
        raise RuntimeError("too many prices are missing")
    pick = lambda k: f[k][cols].where(f[k][cols] > 0)
    p = Prices(pick("Open"), pick("High"), pick("Low"), pick("Close"), f["Volume"][cols], f["Open"]["^NSEI"], f["Close"]["^NSEI"], f["Close"][[*INDIA_DRIVERS, *LATE_DRIVERS]])
    top = Study(p, industries, driver_links(cols, industries)).latest(HOLD).head(TOP)
    return {"as_of": p.close.index[-1].date().isoformat(), "picks": [[s, float(p.close[s].iloc[-1])] for s in top.index]}


async def refresh(db: AsyncSession) -> int:
    """Makes a new list once the last one has run its 20 sessions."""
    last = await db.scalar(select(func.max(ModelPickRow.as_of)))
    if last and date.today() - last < RENEW:
        return 0
    industries = {s: i for s, i in (await db.execute(select(UniverseStockRow.symbol, UniverseStockRow.industry))).all()}
    if len(industries) < 100:
        return 0
    proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "app.quant.live", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await proc.communicate(json.dumps(industries).encode())
    finally:
        if proc.returncode is None:
            proc.kill()
    if proc.returncode:
        raise RuntimeError("the ranking model did not finish")
    made = json.loads(out.decode().strip().splitlines()[-1])
    as_of = date.fromisoformat(made["as_of"])
    if as_of == last:
        return 0
    db.add_all(ModelPickRow(as_of=as_of, symbol=s, model="naive-bayes", rank=i, price=Decimal(str(round(price, 4)))) for i, (s, price) in enumerate(made["picks"], 1))
    await db.commit()
    logger.info("model_picks_made count=%d", len(made["picks"]))
    return len(made["picks"])


async def record(db: AsyncSession, prices: PriceFeed) -> list[ListResult]:
    """How every list has done against NIFTY, from the close it was made on, over at most its 20 sessions."""
    rows = (await db.scalars(select(ModelPickRow).order_by(ModelPickRow.as_of))).all()
    if not rows:
        return []
    start = datetime(rows[0].as_of.year, rows[0].as_of.month, rows[0].as_of.day, tzinfo=timezone.utc)
    closes = await prices.daily_closes([*{r.symbol for r in rows}, BENCHMARK], start)
    out = []
    for as_of in sorted({r.as_of for r in rows}):
        names = [r.symbol for r in rows if r.as_of == as_of and r.symbol in closes]
        # both ends come from one adjusted series, so splits cancel
        window = closes[closes.index.date >= as_of].dropna(subset=[BENCHMARK]).ffill().iloc[: HOLD + 1] if BENCHMARK in closes else closes[:0]
        if len(window) < 2 or not names:
            continue
        change = window.iloc[-1] / window.iloc[0] - 1
        out.append(ListResult(as_of=as_of, sessions=len(window) - 1, finished=len(window) > HOLD, result=float(change[names].mean()), nifty=float(change[BENCHMARK])))
    return out


async def latest(db: AsyncSession, prices: PriceFeed) -> ModelPicks | None:
    last = await db.scalar(select(func.max(ModelPickRow.as_of)))
    if not last:
        return None
    rows = (await db.scalars(select(ModelPickRow).where(ModelPickRow.as_of == last).order_by(ModelPickRow.rank))).all()
    return ModelPicks(as_of=last, model=rows[0].model, hold_sessions=HOLD, note=NOTE, picks=[ModelPick(symbol=r.symbol, rank=r.rank, price=float(r.price)) for r in rows], record=await record(db, prices))


if __name__ == "__main__":
    print(json.dumps(compute(json.load(sys.stdin))))

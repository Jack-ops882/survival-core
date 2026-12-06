"""Yahoo Finance chart data: stocks, ETFs, futures (GC=F, CL=F, ES=F), FX (EURUSD=X), indices.

Free and keyless, but unofficial and delayed: fine for daily signals and paper trading, not for fills.
Quotes are the last price (bid == ask). Each daily bar is keyed to 00:00 UTC of its trading date, so the
strategy treats a session as finished only after midnight UTC.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import httpx

from survival.data.http import get_json
from survival.types import Bar, Quote

BASE = "https://query2.finance.yahoo.com/v8/finance/chart"


def _day_start(ts: int, offset: int) -> int:
    d = datetime.fromtimestamp(ts + offset, timezone.utc).date()
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


class Yahoo:
    name = "yahoo"

    def __init__(self, client: httpx.Client | None = None, sleep=time.sleep):
        self.client = client or httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        self.sleep = sleep

    def _chart(self, symbol: str, start: int, end: int) -> dict:
        body = get_json(self.client, f"{BASE}/{symbol}", {"period1": start, "period2": end, "interval": "1d"},
                        sleep=self.sleep)
        result = (body.get("chart") or {}).get("result") or []
        if not result:
            raise ValueError(f"yahoo returned no data for {symbol}")
        return result[0]

    def daily_bars(self, symbol: str, now: datetime, days: int) -> list[Bar]:
        end = int(now.timestamp())
        res = self._chart(symbol, end - days * 86400, end)
        offset = int(res.get("meta", {}).get("gmtoffset") or 0)
        q = (res.get("indicators", {}).get("quote") or [{}])[0]
        bars: dict[int, Bar] = {}
        for i, ts in enumerate(res.get("timestamp") or []):
            o, h, l, c = (q.get(k, [None])[i] for k in ("open", "high", "low", "close"))
            if None in (o, h, l, c) or c <= 0:
                continue
            key = _day_start(ts, offset)
            bars[key] = Bar(key, float(o), float(h), float(l), float(c))
        return [bars[k] for k in sorted(bars)]

    def quote(self, symbol: str, now: datetime) -> Quote:
        end = int(now.timestamp())
        res = self._chart(symbol, end - 5 * 86400, end)
        price = float(res.get("meta", {}).get("regularMarketPrice") or 0)
        if price <= 0:
            raise ValueError(f"no price for {symbol}")
        return Quote(symbol, price, price, now)

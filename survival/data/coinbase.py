"""Coinbase Advanced Trade public market data. No API key needed."""

from __future__ import annotations

import time
from datetime import datetime

import httpx

from survival.data.http import get_json
from survival.types import Bar, Quote

BASE = "https://api.coinbase.com/api/v3/brokerage/market/products"


class CoinbasePublic:
    name = "coinbase"

    def __init__(self, client: httpx.Client | None = None, sleep=time.sleep):
        self.client = client or httpx.Client(timeout=15, headers={"User-Agent": "survival-core"})
        self.sleep = sleep

    def daily_bars(self, symbol: str, now: datetime, days: int) -> list[Bar]:
        end = int(now.timestamp())
        out: dict[int, Bar] = {}
        start = end - days * 86400
        while start < end:  # 350 candles per request
            chunk_end = min(end, start + 350 * 86400)
            body = get_json(self.client, f"{BASE}/{symbol}/candles",
                            {"start": start, "end": chunk_end, "granularity": "ONE_DAY", "limit": 350}, sleep=self.sleep)
            for c in body.get("candles", []):
                s = int(c["start"])
                out[s] = Bar(s, float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"]))
            start = chunk_end
            if start < end:
                self.sleep(0.2)  # stay well under the public rate limit
        return [out[k] for k in sorted(out)]

    def quote(self, symbol: str, now: datetime) -> Quote:
        body = get_json(self.client, f"{BASE}/{symbol}/ticker", {"limit": 1}, sleep=self.sleep)
        bid, ask = float(body.get("best_bid") or 0), float(body.get("best_ask") or 0)
        if bid <= 0 or ask <= 0 or bid > ask:
            raise ValueError(f"no usable bid/ask for {symbol}")
        return Quote(symbol, bid, ask, now)

"""The data interface every provider implements, and a router with a per-day cache."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from survival.types import Bar, Instrument, Quote


class MarketData(Protocol):
    name: str

    def daily_bars(self, symbol: str, now: datetime, days: int) -> list[Bar]:
        """Daily bars, oldest first. May include today's unfinished bar; the strategy drops it."""

    def quote(self, symbol: str, now: datetime) -> Quote:
        """Best bid and ask now (providers without a book may return bid == ask == last price)."""


class DataRouter:
    """Sends each instrument to its provider. Daily bars are cached for `ttl_seconds`, never across a UTC day."""

    def __init__(self, providers: dict[str, MarketData], ttl_seconds: float = 900):
        self.providers = providers
        self.ttl = ttl_seconds
        self._cache: dict[tuple[str, str, int], tuple[datetime, list[Bar]]] = {}

    def provider(self, inst: Instrument) -> MarketData:
        try:
            return self.providers[inst.data]
        except KeyError as exc:
            raise KeyError(f"{inst.symbol}: no data provider named {inst.data!r}") from exc

    def bars(self, inst: Instrument, now: datetime, days: int) -> list[Bar]:
        key = (inst.data, inst.data_id, days)
        hit = self._cache.get(key)
        if hit is not None:
            fetched, series = hit
            if (now - fetched).total_seconds() < self.ttl and fetched.date() == now.date():
                return series
        series = self.provider(inst).daily_bars(inst.data_id, now, days)
        self._cache[key] = (now, series)
        return series

    def quote(self, inst: Instrument, now: datetime) -> Quote:
        q = self.provider(inst).quote(inst.data_id, now)
        return Quote(inst.symbol, q.bid, q.ask, q.ts)

    def day_range(self, inst: Instrument, now: datetime) -> tuple[float, float, float] | None:
        """(open, high, low) since the last cycle, when a provider knows it (backtests). Live providers return None."""
        fn = getattr(self.provider(inst), "day_range", None)
        return fn(inst.data_id, now) if fn else None

"""The strategy contract, plus helpers every strategy needs.

A strategy is any object with these three things:

    history_days: int
        How many daily bars it wants per instrument.

    signals(bars, instruments, skip, now) -> list[Signal]
        bars: {symbol: daily bars, oldest first}. The newest bar may still be forming; use completed() to drop it.
        Return entry signals, strongest first. Skip symbols in `skip` (already held, just exited, or blocked).
        Each Signal needs a protective stop: the survival instinct sizes the trade by its distance to the stop.

    exit_due(symbol, bars, direction, now) -> bool
        Should the open position in `symbol` (direction 1 long, -1 short) be closed at today's close?

The bot handles everything else: sizing, caps, stops, the cost of living, death. Strategies never place orders.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from survival.types import Bar, Instrument


@dataclass(frozen=True)
class Signal:
    symbol: str
    direction: int  # 1 long, -1 short
    strength: float  # bigger = more conviction; used to rank signals when room is limited
    stop: float  # protective stop price: below the price for longs, above for shorts
    reason: str


class Strategy(Protocol):
    history_days: int

    def signals(self, bars: dict[str, list[Bar]], instruments: list[Instrument], skip: set[str],
                now: datetime) -> list[Signal]: ...

    def exit_due(self, symbol: str, bars: list[Bar], direction: int, now: datetime) -> bool: ...


def completed(bars: list[Bar], now: datetime) -> list[Bar]:
    """Only bars whose period has ended. Deciding on an unfinished bar is look-ahead bias in a backtest."""
    cutoff = now.timestamp()
    return sorted((b for b in bars if b.start + b.seconds <= cutoff), key=lambda b: b.start)


def sma(values: list[float], n: int) -> float | None:
    return sum(values[-n:]) / n if n > 0 and len(values) >= n else None


def average_true_range(bars: list[Bar], n: int = 14) -> float | None:
    if len(bars) < n + 1:
        return None
    ranges = []
    for i in range(len(bars) - n, len(bars)):
        hi, lo, prev = bars[i].high, bars[i].low, bars[i - 1].close
        ranges.append(max(hi - lo, abs(hi - prev), abs(lo - prev)))
    return sum(ranges) / n

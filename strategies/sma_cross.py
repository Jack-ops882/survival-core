"""Template strategy: moving-average trend. Copy this file to start your own.

Use it from config.toml:

    [strategy]
    name = "strategies/sma_cross.py:SmaCross"

    [strategy.params]
    fast = 20
    slow = 50
    stop_atr = 2.5

Rules (deliberately simple; it's here to show the shape, not to make money):
- long while the fast average is above the slow one; short while below (only where the instrument is shortable)
- exit when the averages cross back
- stop at `stop_atr` x the 14-day average true range from the last close

The contract is in survival/strategy/base.py: `history_days`, `signals(...)`, `exit_due(...)`.
The bot does the sizing, caps, stops, the cost of living and death. A strategy only says what and why.
"""

from __future__ import annotations

from datetime import datetime

from survival.config import StrategyConfig
from survival.strategy.base import Signal, average_true_range, completed, sma
from survival.types import Bar, Instrument


class SmaCross:
    def __init__(self, cfg: StrategyConfig):
        p = cfg.params
        self.fast = int(p.get("fast", 20))
        self.slow = int(p.get("slow", 50))
        self.stop_atr = float(p.get("stop_atr", 2.5))
        if not 0 < self.fast < self.slow:
            raise ValueError("strategy.params: need 0 < fast < slow")
        self.history_days = self.slow + 30  # bars the bot fetches per instrument

    def _trend(self, bars: list[Bar], now: datetime) -> tuple[int, float, float, float] | None:
        """(direction, strength, last close, ATR) from completed bars only; None if there isn't enough history."""
        done = completed(bars, now)  # never decide on today's unfinished bar
        closes = [b.close for b in done]
        fast, slow, atr = sma(closes, self.fast), sma(closes, self.slow), average_true_range(done, 14)
        if fast is None or slow is None or not atr:
            return None
        direction = 1 if fast > slow else -1
        return direction, abs(fast / slow - 1), closes[-1], atr

    def signals(self, bars: dict[str, list[Bar]], instruments: list[Instrument], skip: set[str],
                now: datetime) -> list[Signal]:
        out = []
        for inst in instruments:
            if inst.symbol in skip or inst.symbol not in bars:
                continue
            trend = self._trend(bars[inst.symbol], now)
            if trend is None:
                continue
            direction, strength, close, atr = trend
            if direction < 0 and not inst.shortable:
                continue
            stop = close - direction * self.stop_atr * atr
            out.append(Signal(inst.symbol, direction, strength, stop,
                              f"{self.fast}-day average {'above' if direction > 0 else 'below'} the {self.slow}-day"))
        return sorted(out, key=lambda s: s.strength, reverse=True)

    def exit_due(self, symbol: str, bars: list[Bar], direction: int, now: datetime) -> bool:
        trend = self._trend(bars, now)
        return trend is not None and trend[0] != direction

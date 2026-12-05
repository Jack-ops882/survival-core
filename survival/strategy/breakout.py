"""Daily Donchian breakout, long and short.

On completed daily bars only (today's unfinished bar is dropped, so a signal is fixed for the whole day):
- long entry:  close above the highest high of the previous `entry_days`
- short entry: close below the lowest low of the previous `entry_days` (only where the instrument is shortable)
- exit:        close back through the previous `exit_days` extreme (below the low for longs, above the high for shorts)
- stop:        `stop_atr` x the 14-day average true range from the entry price
- no profit target: winners run until the exit rule fires
- trend filter: regime = "self" -> longs only above, shorts only below, each market's own `trend_days` average;
                regime = "<symbol>" -> follow that one market's trend (e.g. BTC-USD for a crypto book)

Backtested on Coinbase crypto and Yahoo stocks/futures/FX in the project this came from: it has a modest edge
on crypto and little to none on the others after costs. Test before trusting it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from survival.config import StrategyConfig
from survival.types import Bar, Instrument


def completed(bars: list[Bar], now: datetime) -> list[Bar]:
    cutoff = now.timestamp()
    return sorted((b for b in bars if b.start + b.seconds <= cutoff), key=lambda b: b.start)


def average_true_range(bars: list[Bar], n: int = 14) -> float | None:
    if len(bars) < n + 1:
        return None
    ranges = []
    for i in range(len(bars) - n, len(bars)):
        hi, lo, prev = bars[i].high, bars[i].low, bars[i - 1].close
        ranges.append(max(hi - lo, abs(hi - prev), abs(lo - prev)))
    return sum(ranges) / n


@dataclass(frozen=True)
class View:
    close: float
    entry_high: float
    entry_low: float
    exit_high: float
    exit_low: float
    atr: float
    trend: float
    last_start: int


def view(bars: list[Bar], cfg: StrategyConfig, now: datetime) -> View | None:
    done = completed(bars, now)
    need = max(cfg.entry_days, cfg.exit_days, cfg.trend_days, 15) + 1
    if len(done) < need:
        return None
    atr = average_true_range(done[-15:], 14)
    if not atr or atr <= 0:
        return None
    entry = done[-1 - cfg.entry_days:-1]
    exit_ = done[-1 - cfg.exit_days:-1]
    closes = [b.close for b in done[-cfg.trend_days:]]
    return View(
        close=done[-1].close,
        entry_high=max(b.high for b in entry),
        entry_low=min(b.low for b in entry),
        exit_high=max(b.high for b in exit_),
        exit_low=min(b.low for b in exit_),
        atr=atr,
        trend=sum(closes) / len(closes),
        last_start=done[-1].start,
    )


@dataclass(frozen=True)
class Signal:
    symbol: str
    direction: int  # 1 long, -1 short
    strength: float  # how far past the breakout level, as a fraction
    stop: float
    reason: str


class Breakout:
    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg

    def _regime(self, views: dict[str, View], symbol: str) -> View | None:
        return views.get(symbol if self.cfg.regime == "self" else self.cfg.regime)

    def exit_due(self, v: View, direction: int) -> bool:
        return v.close < v.exit_low if direction > 0 else v.close > v.exit_high

    def signals(self, views: dict[str, View], instruments: list[Instrument], skip: set[str]) -> list[Signal]:
        out = []
        for inst in instruments:
            v = views.get(inst.symbol)
            regime = self._regime(views, inst.symbol)
            if v is None or regime is None or inst.symbol in skip:
                continue
            if v.close > v.entry_high and regime.close > regime.trend:
                out.append(Signal(inst.symbol, 1, v.close / v.entry_high - 1, v.close - self.cfg.stop_atr * v.atr,
                                  f"closed {v.close:.6g} above its {self.cfg.entry_days}-day high {v.entry_high:.6g}"))
            elif inst.shortable and v.close < v.entry_low and regime.close < regime.trend:
                out.append(Signal(inst.symbol, -1, v.entry_low / v.close - 1, v.close + self.cfg.stop_atr * v.atr,
                                  f"closed {v.close:.6g} below its {self.cfg.entry_days}-day low {v.entry_low:.6g}"))
        return sorted(out, key=lambda s: s.strength, reverse=True)

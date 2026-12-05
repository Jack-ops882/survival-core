"""Reference strategy: daily Donchian breakout, long and short. A starting point, not a money machine.

On completed daily bars only (today's unfinished bar is dropped, so a signal is fixed for the whole day):
- long entry:  close above the highest high of the previous `entry_days`
- short entry: close below the lowest low of the previous `entry_days` (only where the instrument is shortable)
- exit:        close back through the previous `exit_days` extreme (below the low for longs, above the high for shorts)
- stop:        `stop_atr` x the 14-day average true range from the entry price
- no profit target: winners run until the exit rule fires
- trend filter: regime = "self" -> longs only above, shorts only below, each market's own `trend_days` average;
                regime = "<symbol>" -> follow that one market's trend (it must also be a configured instrument)

In the backtests this came from, it had a modest edge on crypto and little to none on stocks, futures and FX
after costs. Write your own strategy (see strategies/sma_cross.py) and test it with `survival backtest --odds`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from survival.config import StrategyConfig
from survival.strategy.base import Signal, average_true_range, completed
from survival.types import Bar, Instrument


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


class Breakout:
    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg
        self.history_days = cfg.trend_days + 40

    def exit_due(self, symbol: str, bars: list[Bar], direction: int, now: datetime) -> bool:
        v = view(bars, self.cfg, now)
        if v is None:
            return False
        return v.close < v.exit_low if direction > 0 else v.close > v.exit_high

    def signals(self, bars: dict[str, list[Bar]], instruments: list[Instrument], skip: set[str],
                now: datetime) -> list[Signal]:
        views = {s: v for s, b in bars.items() if (v := view(b, self.cfg, now)) is not None}
        out = []
        for inst in instruments:
            v = views.get(inst.symbol)
            regime = views.get(inst.symbol if self.cfg.regime == "self" else self.cfg.regime)
            if v is None or regime is None or inst.symbol in skip:
                continue
            if v.close > v.entry_high and regime.close > regime.trend:
                out.append(Signal(inst.symbol, 1, v.close / v.entry_high - 1, v.close - self.cfg.stop_atr * v.atr,
                                  f"closed {v.close:.6g} above its {self.cfg.entry_days}-day high {v.entry_high:.6g}"))
            elif inst.shortable and v.close < v.entry_low and regime.close < regime.trend:
                out.append(Signal(inst.symbol, -1, v.entry_low / v.close - 1, v.close + self.cfg.stop_atr * v.atr,
                                  f"closed {v.close:.6g} below its {self.cfg.entry_days}-day low {v.entry_low:.6g}"))
        return sorted(out, key=lambda s: s.strength, reverse=True)

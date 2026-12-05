"""Survival instinct: turns runway into pressure, and pressure into bigger bets, inside hard caps.

runway   = (net worth - death line) / today's cost of living, in days
pressure = 0 when runway >= comfort_runway_days, rising linearly to 1 as runway reaches 0
risk     = base_risk_pct * (1 + pressure * (max_size_multiplier - 1)), never above max_risk_pct

The bot bets bigger as its runway shrinks, to try to outgrow its costs. The caps (max_risk_pct, the
position and gross-exposure limits in risk.py) decide how fast a losing streak can kill it.
Death is permanent: at or below the death line the bot closes everything and stops.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from survival.config import InstinctConfig


@dataclass(frozen=True)
class LifeState:
    net_worth: float
    daily_burn: float
    runway_days: float
    pressure: float
    size_multiplier: float
    risk_pct: float
    phase: str  # thriving | steady | pressured | desperate | dead

    @property
    def dead(self) -> bool:
        return self.phase == "dead"

    def summary(self) -> str:
        runway = "forever" if math.isinf(self.runway_days) else f"{self.runway_days:.0f} days"
        return (
            f"{self.phase.upper()} | net worth ${self.net_worth:.2f} | burn ${self.daily_burn:.2f}/day | "
            f"runway {runway} | pressure {self.pressure:.0%} | risk {self.risk_pct:.2f}%/trade (x{self.size_multiplier:.2f})"
        )


class SurvivalInstinct:
    def __init__(self, cfg: InstinctConfig, starting_capital: float):
        self.cfg = cfg
        self.starting_capital = starting_capital

    def assess(self, net_worth: float, daily_burn: float, already_dead: bool = False) -> LifeState:
        cfg = self.cfg
        if already_dead or net_worth <= cfg.death_line:
            return LifeState(net_worth, daily_burn, 0.0, 1.0, 0.0, 0.0, "dead")
        room = net_worth - cfg.death_line
        runway = math.inf if daily_burn <= 0 else room / daily_burn
        if math.isinf(runway) or cfg.comfort_runway_days <= 0 or runway >= cfg.comfort_runway_days:
            pressure = 0.0
        else:
            pressure = min(1.0, max(0.0, 1 - runway / cfg.comfort_runway_days))
        multiplier = 1 + pressure * (max(cfg.max_size_multiplier, 1.0) - 1)
        risk = min(cfg.base_risk_pct * multiplier, cfg.max_risk_pct)
        if pressure == 0 and net_worth >= self.starting_capital:
            phase = "thriving"
        elif pressure < 1 / 3:
            phase = "steady"
        elif pressure < 2 / 3:
            phase = "pressured"
        else:
            phase = "desperate"
        return LifeState(net_worth, daily_burn, runway, pressure, multiplier, risk, phase)

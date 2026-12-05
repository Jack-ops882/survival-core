"""Cost of living: a daily burn that grows on a schedule and is charged against the bot's net worth.

The burn is real accounting for the bot. It is subtracted from equity to get net worth, so it shortens the
runway and eventually kills a bot that does not grow faster than its costs. In live mode no money leaves the
account; the burn is a liability on the bot's own books (and a place to record real costs such as AI calls
or server rent via Ledger.record_cost).

daily_rate(t) = base_per_day * (1 + rate) ** periods      (compound)
             = base_per_day * (1 + rate * periods)        (linear)
where periods = whole days/weeks/months (30 days) since birth.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from survival.config import BurnConfig

PERIOD_DAYS = {"none": 0, "daily": 1, "weekly": 7, "monthly": 30}
DAY = 86400.0


class CostOfLiving:
    def __init__(self, cfg: BurnConfig, born: datetime):
        self.cfg = cfg
        self.born = born
        self.period_days = PERIOD_DAYS[cfg.escalation]

    def periods(self, at: datetime) -> int:
        if not self.period_days:
            return 0
        days = max(0.0, (at - self.born).total_seconds() / DAY)
        return int(math.floor(days / self.period_days))

    def daily_rate(self, at: datetime) -> float:
        n = self.periods(at)
        if self.cfg.mode == "linear":
            return self.cfg.base_per_day * (1 + self.cfg.rate * n)
        return self.cfg.base_per_day * (1 + self.cfg.rate) ** n

    def cost_between(self, start: datetime, end: datetime) -> float:
        """Exact cost from start to end, stepping across each escalation boundary."""
        if end <= start:
            return 0.0
        total = 0.0
        t = start
        while t < end:
            if self.period_days:
                n = self.periods(t)
                boundary = self.born + timedelta(days=(n + 1) * self.period_days)
                seg_end = min(end, boundary)
            else:
                seg_end = end
            total += self.daily_rate(t) * (seg_end - t).total_seconds() / DAY
            t = seg_end
        return total

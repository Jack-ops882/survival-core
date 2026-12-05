import math
from datetime import timedelta

import pytest

from survival.config import BurnConfig, InstinctConfig
from survival.life import CostOfLiving, SurvivalInstinct
from tests.conftest import T0


def test_compound_weekly_escalation():
    living = CostOfLiving(BurnConfig(base_per_day=1.0, escalation="weekly", rate=0.10), T0)
    assert living.daily_rate(T0) == 1.0
    assert living.daily_rate(T0 + timedelta(days=6, hours=23)) == 1.0
    assert living.daily_rate(T0 + timedelta(days=7)) == pytest.approx(1.1)
    assert living.daily_rate(T0 + timedelta(days=21)) == pytest.approx(1.331)


def test_linear_monthly_and_none():
    lin = CostOfLiving(BurnConfig(base_per_day=2.0, escalation="monthly", rate=0.5, mode="linear"), T0)
    assert lin.daily_rate(T0 + timedelta(days=61)) == pytest.approx(2.0 * (1 + 0.5 * 2))
    flat = CostOfLiving(BurnConfig(base_per_day=2.0, escalation="none", rate=0.5), T0)
    assert flat.daily_rate(T0 + timedelta(days=400)) == 2.0


def test_cost_between_steps_exactly_across_boundaries():
    living = CostOfLiving(BurnConfig(base_per_day=1.0, escalation="daily", rate=1.0), T0)
    # day 0 costs 1, day 1 costs 2, half of day 2 costs 4 * 0.5
    assert living.cost_between(T0, T0 + timedelta(days=2, hours=12)) == pytest.approx(1 + 2 + 2)
    # split into small steps gives the same total
    total, t = 0.0, T0
    while t < T0 + timedelta(days=2, hours=12):
        nxt = t + timedelta(hours=5)
        total += living.cost_between(t, min(nxt, T0 + timedelta(days=2, hours=12)))
        t = nxt
    assert total == pytest.approx(5.0)


def test_pressure_rises_as_runway_shrinks_and_multiplies_risk():
    inst = SurvivalInstinct(InstinctConfig(death_line=10, comfort_runway_days=100, base_risk_pct=1, max_size_multiplier=3,
                                           max_risk_pct=2.5), starting_capital=100)
    calm = inst.assess(net_worth=110, daily_burn=0.5)  # runway 200 days
    assert calm.pressure == 0 and calm.risk_pct == 1 and calm.phase == "thriving"
    half = inst.assess(net_worth=60, daily_burn=1.0)  # runway 50 of 100
    assert half.pressure == pytest.approx(0.5) and half.size_multiplier == pytest.approx(2.0)
    assert half.risk_pct == pytest.approx(2.0) and half.phase == "pressured"
    near = inst.assess(net_worth=11, daily_burn=1.0)  # runway 1 day
    assert near.phase == "desperate" and near.risk_pct == 2.5  # capped
    free = inst.assess(net_worth=50, daily_burn=0.0)
    assert math.isinf(free.runway_days) and free.pressure == 0


def test_death_is_at_the_line_and_permanent():
    inst = SurvivalInstinct(InstinctConfig(death_line=10), starting_capital=100)
    assert inst.assess(10.0, 1.0).dead
    assert inst.assess(500.0, 1.0, already_dead=True).dead
    assert inst.assess(10.01, 1.0).risk_pct > 0

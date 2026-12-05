from datetime import timedelta

import pytest

from survival.config import BurnConfig, InstinctConfig
from survival.ledger import Ledger
from survival.life import CostOfLiving, SurvivalInstinct
from survival.risk import size_entry
from tests.conftest import T0, crypto, perp


def test_long_round_trip_books_cash_fees_and_trade(tmp_path):
    led = Ledger(tmp_path / "l.sqlite", 100.0, born=T0)
    led.apply_fill("BTC-USD", "buy", 0.5, 100.0, 0.05, "entry", "paper", T0, stop=90.0)
    assert led.cash == pytest.approx(100 - 50 - 0.05)
    assert led.equity({"BTC-USD": 110.0}) == pytest.approx(49.95 + 55)
    pnl = led.apply_fill("BTC-USD", "sell", 0.5, 110.0, 0.055, "exit", "paper", T0)
    assert pnl == pytest.approx(5 - 0.05 - 0.055)
    assert led.positions() == {} and led.cash == pytest.approx(100 + pnl)
    [t] = led.trades()
    assert t["direction"] == "long" and t["pnl"] == pytest.approx(pnl)


def test_short_round_trip_and_flip(tmp_path):
    led = Ledger(tmp_path / "s.sqlite", 100.0, born=T0)
    led.apply_fill("GOLD", "sell", 2, 50.0, 0.0, "short", "paper", T0, stop=55.0)
    assert led.positions()["GOLD"].qty == -2
    assert led.equity({"GOLD": 45.0}) == pytest.approx(100 + 100 - 90)  # cash 200, owes 90
    pnl = led.apply_fill("GOLD", "buy", 3, 45.0, 0.0, "cover and flip", "paper", T0)
    assert pnl == pytest.approx(10.0)
    pos = led.positions()["GOLD"]
    assert pos.qty == pytest.approx(1) and pos.avg_price == 45.0


def test_burn_reduces_net_worth_not_equity(tmp_path):
    led = Ledger(tmp_path / "b.sqlite", 100.0, born=T0)
    living = CostOfLiving(BurnConfig(base_per_day=2.0, escalation="none", rate=0), T0)
    assert led.accrue_burn(living, T0 + timedelta(days=3)) == pytest.approx(6.0)
    assert led.accrue_burn(living, T0 + timedelta(days=3)) == 0.0
    led.record_cost(1.5, "ai", T0, "model call")
    assert led.equity({}) == 100.0 and led.net_worth({}) == pytest.approx(92.5)


def state(net_worth=100.0, burn=0.1, **kw):
    return SurvivalInstinct(InstinctConfig(**kw), 100.0).assess(net_worth, burn)


def test_size_risks_the_instinct_percent_to_the_stop():
    cfgi = InstinctConfig()
    s = size_entry(perp(), 1, 100.0, 90.0, state(), cfgi, cash=100.0, gross_exposure=0, open_positions=0)
    assert s.risk == pytest.approx(1.0)  # 1% of 100
    assert s.qty == pytest.approx(0.1)


def test_pressure_makes_bets_bigger_until_the_caps():
    cfgi = InstinctConfig(comfort_runway_days=100, max_size_multiplier=3, max_risk_pct=2.0)
    pressured = SurvivalInstinct(cfgi, 100.0).assess(60.0, 1.0)  # runway 50 -> x2 -> 2%
    s = size_entry(perp(), 1, 100.0, 90.0, pressured, cfgi, cash=60.0, gross_exposure=0, open_positions=0)
    assert s.risk == pytest.approx(60 * 0.02)
    capped = size_entry(perp(), 1, 100.0, 99.9, pressured, cfgi, cash=60.0, gross_exposure=0, open_positions=0)
    assert capped.notional == pytest.approx(60 * cfgi.max_position_fraction)


def test_cash_only_shorts_whole_units_and_minimums():
    cfgi = InstinctConfig()
    spot = size_entry(crypto(), 1, 100.0, 99.0, state(), cfgi, cash=20.0, gross_exposure=0, open_positions=0)
    assert spot.notional <= 20.0 / 1.001 + 1e-9
    assert not size_entry(crypto(), -1, 100.0, 110.0, state(), cfgi, 100.0, 0, 0).ok  # spot cannot short
    assert size_entry(perp(), -1, 100.0, 110.0, state(), cfgi, 100.0, 0, 0).ok
    whole = size_entry(perp(qty_step=1), 1, 30.0, 20.0, state(net_worth=1000), cfgi, 1000.0, 0, 0)
    assert whole.qty == 1.0
    assert not size_entry(perp(min_order=50), 1, 100.0, 90.0, state(), cfgi, 100.0, 0, 0).ok
    full = size_entry(perp(), 1, 100.0, 90.0, state(), cfgi, 100.0, gross_exposure=150.0, open_positions=0)
    assert not full.ok  # gross exposure cap already used
    assert not size_entry(perp(), 1, 100.0, 90.0, state(), cfgi, 100.0, 0, open_positions=6).ok

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from survival.config import StrategyConfig
from survival.strategy import Breakout, completed, load_strategy, view
from tests.conftest import crypto, perp, series

ROOT = Path(__file__).parent.parent


def now_after(bars):
    return datetime.fromtimestamp(bars[-1].start + 86400 + 300, timezone.utc)


def test_unfinished_bar_is_dropped_and_windows_exclude_the_signal_day():
    bars = series([100] * 130 + [110])
    assert completed(bars, now_after(bars) - timedelta(days=1))[-1].close == 100
    v = view(bars, StrategyConfig(), now_after(bars))
    assert v.close == 110 and round(v.entry_high, 6) == 101.0 and round(v.exit_low, 6) == 99.0


def test_breakout_long_short_and_regime():
    cfg = StrategyConfig()
    up = series([100] * 130 + [110])
    down = series([120] * 100 + [100] * 30 + [90])
    now = now_after(up)
    bars = {"BTC-USD": up, "GOLD": down}
    sigs = Breakout(cfg).signals(bars, [crypto(), perp()], set(), now)
    assert {(s.symbol, s.direction) for s in sigs} == {("BTC-USD", 1), ("GOLD", -1)}
    assert next(s for s in sigs if s.direction == 1).stop < 110
    assert Breakout(cfg).signals({"X": down}, [crypto("X")], set(), now) == []  # spot can't short
    assert Breakout(StrategyConfig(regime="GOLD")).signals(bars, [crypto()], set(), now) == []  # regime down
    assert Breakout(cfg).signals(bars, [crypto(), perp()], {"BTC-USD", "GOLD"}, now) == []  # skip honored


def test_breakout_exit_rules():
    fall = series([100] * 130 + [90])
    b = Breakout(StrategyConfig())
    assert b.exit_due("BTC-USD", fall, 1, now_after(fall))
    assert not b.exit_due("BTC-USD", fall, -1, now_after(fall))


def test_load_builtin_file_and_module_strategies(tmp_path, monkeypatch):
    assert isinstance(load_strategy(StrategyConfig()), Breakout)
    sma = load_strategy(StrategyConfig(name=f"{ROOT}/strategies/sma_cross.py:SmaCross", params={"fast": 5, "slow": 10}))
    assert sma.history_days == 40
    (tmp_path / "mystrat.py").write_text(
        "class Mine:\n"
        "    def __init__(self, cfg): self.history_days = cfg.params['days']\n"
        "    def signals(self, bars, instruments, skip, now): return []\n"
        "    def exit_due(self, symbol, bars, direction, now): return False\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    assert load_strategy(StrategyConfig(name="mystrat:Mine", params={"days": 7})).history_days == 7
    with pytest.raises(ValueError, match="unknown strategy"):
        load_strategy(StrategyConfig(name="nope"))
    (tmp_path / "broken.py").write_text("class Half:\n    def __init__(self, cfg): pass\n")
    with pytest.raises(TypeError, match="history_days"):
        load_strategy(StrategyConfig(name="broken:Half"))


def test_sma_cross_template():
    cfg = StrategyConfig(name=f"{ROOT}/strategies/sma_cross.py:SmaCross", params={"fast": 5, "slow": 20, "stop_atr": 2})
    strat = load_strategy(cfg)
    up = series([100 + i for i in range(60)])
    down = series([200 - i for i in range(60)])
    now = now_after(up)
    sigs = strat.signals({"BTC-USD": up, "GOLD": down, "X": down}, [crypto(), perp(), crypto("X")], set(), now)
    assert {(s.symbol, s.direction) for s in sigs} == {("BTC-USD", 1), ("GOLD", -1)}  # X is spot: no short
    assert all((s.stop < 160) if s.direction > 0 else (s.stop > 141) for s in sigs)
    assert strat.exit_due("BTC-USD", down, 1, now) and not strat.exit_due("BTC-USD", up, 1, now)
    with pytest.raises(ValueError):
        load_strategy(StrategyConfig(name=cfg.name, params={"fast": 30, "slow": 20}))

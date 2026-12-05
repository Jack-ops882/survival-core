from datetime import datetime, timedelta, timezone

from survival.config import StrategyConfig
from survival.strategy import Breakout, completed, view
from tests.conftest import T0, crypto, perp, series


def now_after(bars):
    return datetime.fromtimestamp(bars[-1].start + 86400 + 300, timezone.utc)


def test_unfinished_bar_is_dropped_and_windows_exclude_the_signal_day():
    bars = series([100] * 130 + [110])
    now = now_after(bars) - timedelta(days=1)  # mid-way through the last bar
    assert completed(bars, now)[-1].close == 100
    v = view(bars, StrategyConfig(), now_after(bars))
    assert v.close == 110 and round(v.entry_high, 6) == 101.0 and round(v.exit_low, 6) == 99.0


def test_long_short_and_regime():
    cfg = StrategyConfig()
    up = series([100] * 130 + [110])
    down = series([120] * 100 + [100] * 30 + [90])
    views = {"BTC-USD": view(up, cfg, now_after(up)), "GOLD": view(down, cfg, now_after(down))}
    sigs = Breakout(cfg).signals(views, [crypto(), perp()], skip=set())
    assert {(s.symbol, s.direction) for s in sigs} == {("BTC-USD", 1), ("GOLD", -1)}
    long = next(s for s in sigs if s.direction == 1)
    assert long.stop < 110
    # spot crypto cannot short; a regime symbol in a downtrend blocks longs
    assert Breakout(cfg).signals({"X": views["GOLD"]}, [crypto("X")], set()) == []
    btc_regime = StrategyConfig(regime="GOLD")
    assert Breakout(btc_regime).signals(views, [crypto()], set()) == []


def test_exit_rules():
    cfg = StrategyConfig()
    b = Breakout(cfg)
    fall = series([100] * 130 + [90])
    v = view(fall, cfg, now_after(fall))
    assert b.exit_due(v, 1) and not b.exit_due(v, -1)

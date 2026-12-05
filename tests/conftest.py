from datetime import datetime, timedelta, timezone

import pytest

from survival.config import BurnConfig, Config, InstinctConfig, StrategyConfig
from survival.types import Bar, Instrument

DAY = 86400
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def crypto(symbol="BTC-USD", **kw):
    values = dict(symbol=symbol, asset_class="crypto", data="hist", broker="paper", fee_rate=0.001, slippage=0.0, min_order=1)
    values.update(kw)
    return Instrument(**values)


def perp(symbol="GOLD", **kw):
    values = dict(symbol=symbol, asset_class="commodity", data="hist", broker="paper", shortable=True, margin=True,
                  fee_rate=0.0, slippage=0.0, min_order=1)
    values.update(kw)
    return Instrument(**values)


def cfg(tmp_path, instruments=None, **kw):
    values = dict(
        starting_capital=100.0,
        db_path=tmp_path / "book.sqlite",
        kill_file=tmp_path / "KILL",
        burn=BurnConfig(base_per_day=0.0, escalation="none", rate=0.0),
        instinct=InstinctConfig(),
        strategy=StrategyConfig(),
        instruments=instruments or [crypto()],
    )
    values.update(kw)
    c = Config(**values)
    c.check()
    return c


def series(closes, start=T0, width=0.01):
    """Daily bars from a list of closes; highs/lows are +/- width around open/close."""
    bars, prev = [], closes[0]
    for i, c in enumerate(closes):
        s = int((start + timedelta(days=i)).timestamp())
        bars.append(Bar(s, prev, max(prev, c) * (1 + width), min(prev, c) * (1 - width), c))
        prev = c
    return bars


@pytest.fixture
def t0():
    return T0

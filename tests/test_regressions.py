"""Regression tests for confirmed defects.

Every case here failed before the corresponding fix and must keep passing afterwards. All of them run
offline: brokers are driven by httpx.MockTransport or tiny fake clients, no key is read and no order leaves
the process.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from survival.backtest import HistoricalData, fetch_history
from survival.bot import Bot
from survival.brokers.alpaca import AlpacaBroker
from survival.brokers.coinbase import CoinbaseBroker
from survival.brokers.paper import PaperBroker
from survival.config import InstinctConfig, StrategyConfig
from survival.data.base import DataRouter
from survival.ledger import Ledger
from survival.life import SurvivalInstinct
from survival.notify import RecordingNotifier
from survival.risk import size_entry
from survival.strategy import Signal
from survival.types import Bar, Instrument, OrderRequest, OrderResult, Quote
from tests.conftest import T0, cfg, crypto, perp, series

ROOT = Path(__file__).parent.parent
Q = Quote("SPY", 100.0, 100.2, T0)


def day_after(bars, i=-1):
    return datetime.fromtimestamp(bars[i].start + 86400, timezone.utc) + timedelta(minutes=10)


def alpaca(handler, key="k", secret="s"):
    client = httpx.Client(
        base_url="https://paper-api.alpaca.markets",
        transport=httpx.MockTransport(handler),
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
    )
    return AlpacaBroker(key, secret, client=client, poll_seconds=0, sleep=lambda s: None)


def spy_order(client_id="sv-1"):
    return OrderRequest(Instrument("SPY", "etf", "yahoo", "alpaca", fee_rate=0.0), "buy", 3, "test", client_id)


# 1. Alpaca: an HTTP 5xx on the order POST has an unknown outcome, a 4xx is a real rejection.
def test_alpaca_server_error_is_pending_but_client_error_is_rejected():
    pending = alpaca(lambda request: httpx.Response(503, text="upstream down")).submit(spy_order(), Q)
    assert pending.status == "pending"
    assert alpaca(lambda request: httpx.Response(429)).submit(spy_order(), Q).status == "pending"
    rejected = alpaca(lambda request: httpx.Response(400, json={"message": "bad qty"})).submit(spy_order(), Q)
    assert rejected.status == "rejected"


def test_a_pending_order_halts_new_entries_and_books_nothing(tmp_path):
    class PendingBroker:
        name = "paper"

        def submit(self, order, quote):
            return OrderResult("pending", message="outcome unknown")

    c = cfg(tmp_path, instruments=[perp(fee_rate=0.0, slippage=0.0)])
    ledger = Ledger(c.db_path, c.starting_capital, born=T0)
    notes = RecordingNotifier()
    bot = Bot(c, ledger, DataRouter({"hist": HistoricalData({})}, ttl_seconds=0), {"paper": PendingBroker()},
              notes, lambda: T0)
    assert bot._trade(perp(), "buy", 1, Quote("GOLD", 100.0, 100.0, T0), "entry", T0) is None
    assert bot.halted() and "GOLD" in bot.halted()
    assert ledger.positions() == {} and ledger.trades() == []
    assert any(m.startswith("HALTED:") for m in notes.messages)


# 2. Alpaca: a "filled" status without a usable average price must not reach the ledger as 0.
def test_alpaca_fill_without_an_average_price_is_pending(tmp_path):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"id": "o1", "status": "accepted", "filled_qty": "0"})
        return httpx.Response(200, json={"id": "o1", "status": "filled", "filled_qty": "3",
                                         "filled_avg_price": None})

    result = alpaca(handler).submit(spy_order(), Q)
    assert result.status == "pending"
    assert result.filled_qty == 0.0 and result.avg_price == 0.0  # never handed to apply_fill as a price

    class StaticBroker:
        name = "paper"

        def submit(self, order, quote):
            return result

    c = cfg(tmp_path, instruments=[crypto(fee_rate=0.0, slippage=0.0)])
    ledger = Ledger(c.db_path, c.starting_capital, born=T0)
    bot = Bot(c, ledger, DataRouter({"hist": HistoricalData({"BTC-USD": series([100.0] * 5)})}, ttl_seconds=0),
              {"paper": StaticBroker()}, RecordingNotifier(), lambda: T0)
    assert bot._trade(crypto(), "buy", 0.5, Quote("BTC-USD", 100.0, 100.0, T0), "entry", T0) is None
    assert ledger.positions() == {} and bot.halted()


# 3. Coinbase: errors while polling an accepted order must not escape submit().
class FakeCoinbase:
    def __init__(self, poll):
        self.poll = poll
        self.created = None

    def create_order(self, **kwargs):
        self.created = kwargs
        return {"success": True, "success_response": {"order_id": "cb1"}}

    def get_order(self, order_id):
        if isinstance(self.poll, Exception):
            raise self.poll
        return {"order": self.poll}


def coinbase_order():
    inst = Instrument("BTC-USD", "crypto", "coinbase", "coinbase", fee_rate=0.009)
    return OrderRequest(inst, "buy", 0.5, "test", "sv-cb")


def test_coinbase_poll_error_is_pending_not_an_exception():
    client = FakeCoinbase(httpx.ConnectError("network down"))
    result = CoinbaseBroker("", "", client=client, sleep=lambda s: None).submit(coinbase_order(), Q)
    assert result.status == "pending" and result.broker_order_id == "cb1"


def test_coinbase_fill_without_an_average_price_is_pending():
    client = FakeCoinbase({"status": "FILLED", "filled_size": "0.5", "average_filled_price": "0",
                           "total_fees": "0", "size_in_quote": False})
    result = CoinbaseBroker("", "", client=client, sleep=lambda s: None).submit(coinbase_order(), Q)
    assert result.status == "pending" and result.filled_qty == 0.0


def test_coinbase_filled_without_a_size_keeps_polling_and_ends_pending():
    # Guard: a contradictory FILLED/0 fill is an unknown outcome, never a rejection.
    client = FakeCoinbase({"status": "FILLED", "filled_size": "0", "average_filled_price": "0",
                           "total_fees": "0", "size_in_quote": False})
    result = CoinbaseBroker("", "", client=client, sleep=lambda s: None).submit(coinbase_order(), Q)
    assert result.status == "pending"


def test_coinbase_quote_sized_buy_still_converts_base_size():
    client = FakeCoinbase({"status": "FILLED", "filled_size": "50.1", "average_filled_price": "100.2",
                           "total_fees": "0.45", "size_in_quote": True})
    result = CoinbaseBroker("", "", client=client, sleep=lambda s: None).submit(coinbase_order(), Q)
    assert result.status == "filled" and abs(result.filled_qty - 0.5) < 1e-12


# 4. The backtest must warm up as many bars as the strategy asks for at runtime, even with gaps.
def test_fetch_history_warms_up_the_strategys_history_days(tmp_path, monkeypatch):
    import survival.app as app

    seen = {}

    class FakeProvider:
        name = "fake"

        def daily_bars(self, symbol, now, days):
            seen["days"] = days
            return []

        def quote(self, symbol, now):
            raise ValueError("offline")

    monkeypatch.setitem(app.PROVIDERS, "fake", FakeProvider)
    strategy = StrategyConfig(name=f"{ROOT}/strategies/sma_cross.py:SmaCross", params={"fast": 20, "slow": 200})
    c = cfg(tmp_path, instruments=[crypto(data="fake")], strategy=strategy)
    start, end = T0, T0 + timedelta(days=400)
    fetch_history(c, start, end)
    span = (end - start).days
    # SmaCross(fast=20, slow=200).history_days == 230; the old lookback was trend_days + 60 == 160.
    assert seen["days"] - span >= 230


def test_fetch_history_widens_the_window_when_gaps_leave_it_short(tmp_path, monkeypatch):
    import survival.app as app

    calls = []

    class GappedProvider:
        name = "gapped"

        def daily_bars(self, symbol, now, days):
            calls.append(days)
            start = now - timedelta(days=days)
            bars = []
            for i in range(days):
                d = start + timedelta(days=i)
                if d.weekday() >= 5:  # weekends
                    continue
                if d.timetuple().tm_yday % 37 == 0:  # about ten holidays a year
                    continue
                if (d.toordinal() * 7919) % 100 < 10:  # ~10% missing sessions
                    continue
                px = 100.0 + i * 0.01
                bars.append(Bar(int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()),
                                px, px * 1.01, px * 0.99, px))
            return bars

        def quote(self, symbol, now):
            raise ValueError("offline")

    monkeypatch.setitem(app.PROVIDERS, "gapped", GappedProvider)
    strategy = StrategyConfig(name=f"{ROOT}/strategies/sma_cross.py:SmaCross", params={"fast": 100, "slow": 300})
    c = cfg(tmp_path, instruments=[crypto(data="gapped")], strategy=strategy)
    start, end = T0, T0 + timedelta(days=400)
    history = fetch_history(c, start, end)
    ready = [b for b in history.bars["BTC-USD"] if b.start + b.seconds <= start.timestamp()]
    assert len(ready) >= 330  # SmaCross(100, 300).history_days == 330
    assert len(calls) >= 2 and calls[-1] > calls[0]  # the first window was short, so it was widened


# 5. Death is permanent, so anything it could not close must be flagged, never silently kept.
def test_death_flags_positions_it_could_not_close(tmp_path):
    bars = series([100.0] * 5)
    inst = crypto(fee_rate=0.0, slippage=0.0)
    c = cfg(tmp_path, instruments=[inst])
    now = day_after(bars)
    ledger = Ledger(c.db_path, c.starting_capital, born=now - timedelta(days=1))
    ledger.apply_fill(inst.symbol, "buy", 0.5, 100.0, 0.0, "entry", "paper", now)
    ledger.record_cost(95.0, "test", now, "push net worth under the death line")

    class RejectSells:
        name = "paper"

        def submit(self, order, quote):
            if order.side == "sell":
                return OrderResult("rejected", message="venue closed")
            return OrderResult("filled", order.qty, quote.ask, 0.0)

    notes = RecordingNotifier()
    bot = Bot(c, ledger, DataRouter({"hist": HistoricalData({inst.symbol: bars})}, ttl_seconds=0),
              {"paper": RejectSells()}, notes, lambda: now)
    life = bot.cycle()
    assert life.dead and bot.ledger.dead
    assert inst.symbol in bot.ledger.positions()  # the venue refused; the books stay honest
    assert inst.symbol in bot.halted()
    message = next(m for m in notes.messages if "DEATH LEFT OPEN POSITIONS" in m)
    assert f"{inst.symbol} +0.5" in message and "stop none" in message  # what is open, at what size
    assert "no longer watched" in message  # nothing monitors the stop after death


# 6. A pending order must stop the rest of the entry loop: no new risk on an unknown outcome.
class TwoSignals:
    history_days = 5

    def signals(self, bars, instruments, skip, now):
        return [Signal("GOLD", 1, 1.0, 90.0, "first"), Signal("SPY", 1, 0.5, 90.0, "second")]

    def exit_due(self, symbol, bars, direction, now):
        return False


def test_pending_entry_stops_the_rest_of_the_signal_loop(tmp_path):
    calls = []

    class PendingFirst:
        name = "paper"

        def submit(self, order, quote):
            calls.append(order.instrument.symbol)
            if order.instrument.symbol == "GOLD":
                return OrderResult("pending", message="gateway timeout")
            return OrderResult("filled", order.qty, quote.ask, 0.0)

    bars = series([100.0] * 5)
    gold = perp(fee_rate=0.0, slippage=0.0)
    spy = Instrument("SPY", "etf", "hist", "paper", fee_rate=0.0, slippage=0.0, min_order=1)
    c = cfg(tmp_path, instruments=[gold, spy])
    now = day_after(bars)
    ledger = Ledger(c.db_path, c.starting_capital, born=now)
    notes = RecordingNotifier()
    bot = Bot(c, ledger, DataRouter({"hist": HistoricalData({"GOLD": bars, "SPY": bars})}, ttl_seconds=0),
              {"paper": PendingFirst()}, notes, lambda: now, strategy=TwoSignals())
    bot.cycle()
    assert calls == ["GOLD"]  # the pending GOLD order halted entries before SPY was tried
    assert ledger.positions() == {}
    assert "GOLD" in bot.halted()
    assert any("no further entries" in m for m in notes.messages)


# 7. A stop-out is an exit: the symbol belongs in `skip` for the rest of that cycle.
class AlwaysLong:
    history_days = 5

    def signals(self, bars, instruments, skip, now):
        return [Signal("GOLD", 1, 1.0, 95.0, "always long")]

    def exit_due(self, symbol, bars, direction, now):
        return False


def test_stop_out_is_not_reentered_in_the_same_cycle(tmp_path):
    bars = series([100.0] * 3)
    bars[2] = Bar(bars[2].start, 100.0, 101.0, 90.0, 100.0)  # gaps through the 95 stop, closes back at 100
    inst = perp(fee_rate=0.0, slippage=0.0)
    c = cfg(tmp_path, instruments=[inst])
    clock = [day_after(bars, 0)]
    ledger = Ledger(c.db_path, c.starting_capital, born=clock[0])
    notes = RecordingNotifier()
    bot = Bot(c, ledger, DataRouter({"hist": HistoricalData({"GOLD": bars})}, ttl_seconds=0),
              {"paper": PaperBroker()}, notes, lambda: clock[0], strategy=AlwaysLong())
    bot.cycle()
    assert bot.ledger.positions()["GOLD"].qty > 0
    clock[0] = day_after(bars)
    bot.cycle()
    assert bot.ledger.positions() == {}
    assert [(t["reason"], round(t["pnl"], 6)) for t in bot.ledger.trades()] == [("stop", -1.0)]
    assert any(m.startswith("STOP GOLD") for m in notes.messages)


# 8. The cash-only cap must survive the slippage the fill actually pays.
def test_cash_only_sizing_never_overspends_cash(tmp_path):
    inst = crypto(fee_rate=0.001, slippage=0.02, min_order=1)
    caps = InstinctConfig(max_position_fraction=1.0, max_gross_exposure=2.0)
    state = SurvivalInstinct(caps, 100.0).assess(100.0, 0.0)
    sizing = size_entry(inst, 1, 100.0, 99.0, state, caps, cash=100.0, gross_exposure=0.0, open_positions=0)
    assert sizing.ok
    ledger = Ledger(tmp_path / "cash.sqlite", 100.0, born=T0)
    fill = PaperBroker().submit(OrderRequest(inst, "buy", sizing.qty, "test", "sv-1"), Quote("BTC-USD", 100.0, 100.0, T0))
    assert fill.status == "filled" and fill.avg_price == pytest.approx(102.0)
    ledger.apply_fill(inst.symbol, "buy", fill.filled_qty, fill.avg_price, fill.fee, "test", "paper", T0)
    assert ledger.cash >= -1e-9

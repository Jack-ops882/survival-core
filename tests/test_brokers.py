import json
from datetime import timezone

import httpx

from survival.brokers import ManualBroker, PaperBroker
from survival.brokers.alpaca import AlpacaBroker
from survival.brokers.coinbase import CoinbaseBroker
from survival.notify import RecordingNotifier
from survival.types import Instrument, OrderRequest, Quote
from tests.conftest import T0, crypto

Q = Quote("BTC-USD", 100.0, 100.2, T0)


def order(inst=None, side="buy", qty=0.5):
    return OrderRequest(inst or crypto(slippage=0.001, fee_rate=0.002), side, qty, "test", "sv-abc")


def test_paper_fills_at_touch_with_slippage_and_fee():
    r = PaperBroker().submit(order(), Q)
    assert r.status == "filled" and r.avg_price == 100.2 * 1.001
    assert abs(r.fee - 0.5 * r.avg_price * 0.002) < 1e-12
    s = PaperBroker().submit(order(side="sell"), Q)
    assert s.avg_price == 100.0 * 0.999


def test_manual_sends_instructions_and_assumes_the_fill():
    notes = RecordingNotifier()
    inst = Instrument("GOLD", "commodity", "yahoo", "manual", data_symbol="GC=F", broker_symbol="GC-PERP", fee_rate=0.0003)
    r = ManualBroker(notes).submit(OrderRequest(inst, "sell", 2, "breakdown", "sv-1"), Quote("GOLD", 4000, 4001, T0))
    assert r.status == "filled" and r.avg_price == 4000 and r.raw["assumed"]
    assert "PLACE BY HAND: SELL 2 GC-PERP" in notes.messages[0]


def test_alpaca_sends_the_documented_order_and_reads_the_fill():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={"id": "o1", "status": "accepted", "filled_qty": "0"})
        return httpx.Response(200, json={"id": "o1", "status": "filled", "filled_qty": "3", "filled_avg_price": "500.5"})

    client = httpx.Client(base_url="https://paper-api.alpaca.markets", transport=httpx.MockTransport(handler),
                          headers={"APCA-API-KEY-ID": "k", "APCA-API-SECRET-KEY": "s"})
    spy = Instrument("SPY", "etf", "yahoo", "alpaca", fee_rate=0.0)
    r = AlpacaBroker("k", "s", client=client, sleep=lambda s: None).submit(OrderRequest(spy, "buy", 3, "t", "sv-2"), Q)
    body = json.loads(seen[0].content)
    assert body == {"symbol": "SPY", "qty": "3", "side": "buy", "type": "market", "time_in_force": "day", "client_order_id": "sv-2"}
    assert seen[0].headers["APCA-API-KEY-ID"] == "k"
    assert r.status == "filled" and r.filled_qty == 3 and r.avg_price == 500.5
    sol = Instrument("SOL-USD", "crypto", "coinbase", "alpaca", broker_symbol="SOL/USD")
    AlpacaBroker("k", "s", client=client, sleep=lambda s: None).submit(OrderRequest(sol, "sell", 1.25, "t", "sv-3"), Q)
    body = json.loads(seen[2].content)
    assert body["symbol"] == "SOL/USD" and body["time_in_force"] == "gtc" and body["qty"] == "1.25"


def test_alpaca_network_error_is_pending_not_a_guess():
    def boom(request):
        raise httpx.ConnectError("down")

    client = httpx.Client(base_url="https://x", transport=httpx.MockTransport(boom))
    r = AlpacaBroker("k", "s", client=client).submit(order(), Q)
    assert r.status == "pending"


class FakeCoinbase:
    def __init__(self, order_payload):
        self.created = None
        self.payload = order_payload

    def create_order(self, **kw):
        self.created = kw
        return {"success": True, "success_response": {"order_id": "cb1"}}

    def get_order(self, order_id):
        return {"order": self.payload}


def test_coinbase_buy_uses_quote_size_and_converts_size_in_quote():
    fake = FakeCoinbase({"status": "FILLED", "filled_size": "50.1", "average_filled_price": "100.2",
                         "total_fees": "0.45", "size_in_quote": True})
    r = CoinbaseBroker("", "", client=fake, sleep=lambda s: None).submit(order(), Q)
    assert fake.created["order_configuration"] == {"market_market_ioc": {"quote_size": "50.1"}}
    assert fake.created["side"] == "BUY" and fake.created["product_id"] == "BTC-USD"
    assert r.status == "filled" and abs(r.filled_qty - 0.5) < 1e-12 and r.fee == 0.45


def test_coinbase_sell_uses_base_size():
    fake = FakeCoinbase({"status": "FILLED", "filled_size": "0.5", "average_filled_price": "99.9", "total_fees": "0.4",
                         "size_in_quote": False})
    r = CoinbaseBroker("", "", client=fake, sleep=lambda s: None).submit(order(side="sell"), Q)
    assert fake.created["order_configuration"] == {"market_market_ioc": {"base_size": "0.5"}}
    assert r.filled_qty == 0.5

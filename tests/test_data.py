from datetime import datetime, timezone

import httpx
import pytest

from survival.data.coinbase import CoinbasePublic
from survival.data.http import get_json
from survival.data.yahoo import Yahoo

NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)


def test_get_json_retries_rate_limits_then_succeeds():
    calls, slept = [], []

    def handler(request):
        calls.append(1)
        return httpx.Response(429 if len(calls) < 3 else 200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert get_json(client, "https://x/y", sleep=slept.append) == {"ok": True}
    assert len(calls) == 3 and slept == [1.0, 2.0]


def test_get_json_gives_up_and_does_not_retry_client_errors():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(httpx.HTTPStatusError):
        get_json(client, "https://x/y", attempts=2, sleep=lambda s: None)
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(404)))
    with pytest.raises(httpx.HTTPStatusError):
        get_json(client, "https://x/y", sleep=lambda s: None)
    assert len(calls) == 1


def test_coinbase_candles_and_ticker():
    def handler(request):
        if request.url.path.endswith("/candles"):
            return httpx.Response(200, json={"candles": [
                {"start": "1764806400", "open": "1", "high": "3", "low": "0.5", "close": "2", "volume": "9"},
                {"start": "1764720000", "open": "1", "high": "2", "low": "1", "close": "1", "volume": "9"}]})
        return httpx.Response(200, json={"best_bid": "99.5", "best_ask": "100.5"})

    cb = CoinbasePublic(httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    bars = cb.daily_bars("BTC-USD", NOW, 3)
    assert [b.close for b in bars] == [1.0, 2.0]  # sorted oldest first
    q = cb.quote("BTC-USD", NOW)
    assert (q.bid, q.ask) == (99.5, 100.5)


def test_yahoo_bars_keyed_to_trading_date_and_quote():
    payload = {"chart": {"result": [{
        "meta": {"gmtoffset": -18000, "regularMarketPrice": 3820.1},
        "timestamp": [1764910800, 1764997200],  # 05:00 UTC on Dec 5 and Dec 6, 2025
        "indicators": {"quote": [{"open": [1, 2], "high": [2, 3], "low": [0.5, None], "close": [1.5, 2.5]}]},
    }]}}
    y = Yahoo(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload))), sleep=lambda s: None)
    bars = y.daily_bars("GC=F", NOW, 10)
    assert len(bars) == 1  # the row with a missing low is dropped
    assert datetime.fromtimestamp(bars[0].start, timezone.utc) == datetime(2025, 12, 5, tzinfo=timezone.utc)
    assert y.quote("GC=F", NOW).ask == 3820.1

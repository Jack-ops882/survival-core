"""Coinbase Advanced Trade spot, through the official SDK (pip install "survival-core[coinbase]").

Market IOC orders: buys are sent as a USD amount (quote_size), sells as a coin amount (base_size).
Fill gotcha: an order sent with quote_size can report filled_size in USD (size_in_quote = true); the coin
amount is then filled_size / average_filled_price. Spot only: no shorts, no margin.
Use a CDP key with view + trade permission and transfer OFF.
"""

from __future__ import annotations

import time

from survival.types import OrderRequest, OrderResult, Quote


def _as_dict(obj) -> dict:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    return dict(getattr(obj, "__dict__", {}))


def _fmt(x: float, places: int) -> str:
    return f"{x:.{places}f}".rstrip("0").rstrip(".")


class CoinbaseBroker:
    name = "coinbase"

    def __init__(self, key: str, secret: str, client=None, poll_seconds: float = 1.0, poll_attempts: int = 10, sleep=time.sleep):
        if client is None:
            if not key or not secret:
                raise ValueError("Coinbase needs COINBASE_API_KEY and COINBASE_API_SECRET")
            from coinbase.rest import RESTClient  # optional dependency

            client = RESTClient(api_key=key, api_secret=secret)
        self.client = client
        self.poll_seconds, self.poll_attempts, self.sleep = poll_seconds, poll_attempts, sleep

    def submit(self, order: OrderRequest, quote: Quote) -> OrderResult:
        inst = order.instrument
        if order.side == "buy":
            config = {"market_market_ioc": {"quote_size": _fmt(order.qty * quote.ask, 2)}}
        else:
            config = {"market_market_ioc": {"base_size": _fmt(order.qty, 8)}}
        try:
            placed = _as_dict(self.client.create_order(
                client_order_id=order.client_id, product_id=inst.broker_id, side=order.side.upper(),
                order_configuration=config,
            ))
        except Exception as exc:  # network or SDK error: the order may or may not exist
            return OrderResult("pending", message=f"create_order failed, outcome unknown: {type(exc).__name__}")
        if not placed.get("success", True):
            return OrderResult("rejected", message=str(placed.get("error_response") or placed)[:200], raw=placed)
        order_id = (placed.get("success_response") or {}).get("order_id") or placed.get("order_id", "")
        raw: dict = {}
        for _ in range(self.poll_attempts):
            try:
                raw = _as_dict(self.client.get_order(order_id))
            except Exception as exc:  # the order exists; we just cannot read its state
                return OrderResult("pending", broker_order_id=order_id,
                                   message=f"could not read the order ({type(exc).__name__}); check it by hand")
            raw = raw.get("order", raw)
            status = raw.get("status")
            if status in {"FILLED", "CANCELLED", "EXPIRED"}:
                size = float(raw.get("filled_size") or 0)
                if size > 0:
                    avg = float(raw.get("average_filled_price") or 0)
                    if avg <= 0:
                        return OrderResult("pending", broker_order_id=order_id,
                                           message=f"{status} with {size} filled and no average price; check it by hand",
                                           raw=raw)
                    qty = size / avg if raw.get("size_in_quote") else size
                    return OrderResult("filled", qty, avg, float(raw.get("total_fees") or 0), broker_order_id=order_id, raw=raw)
                if status in {"CANCELLED", "EXPIRED"}:
                    return OrderResult("rejected", broker_order_id=order_id, message=str(status), raw=raw)
                # FILLED with no size reported yet: poll again rather than call it rejected.
            if status == "FAILED":
                return OrderResult("rejected", broker_order_id=order_id, message=str(status), raw=raw)
            self.sleep(self.poll_seconds)
        return OrderResult("pending", broker_order_id=order_id, message="not filled yet; check it by hand", raw=raw)

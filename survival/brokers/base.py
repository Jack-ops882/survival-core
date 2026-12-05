"""The broker interface. To add a wallet or exchange, implement `submit` and register it in app.py.

submit() receives a market order and the current quote. It must return an OrderResult:
- "filled":   filled_qty, avg_price and fee are what really happened (partial fills: filled_qty < order.qty)
- "rejected": nothing happened; the bot logs it and moves on
- "pending":  the outcome is unknown; the bot stops opening new positions until a human checks
Never raise for a normal rejection. Raise only for programming errors.
"""

from __future__ import annotations

from typing import Protocol

from survival.types import OrderRequest, OrderResult, Quote


class Broker(Protocol):
    name: str

    def submit(self, order: OrderRequest, quote: Quote) -> OrderResult: ...

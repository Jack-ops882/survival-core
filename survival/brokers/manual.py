"""For wallets with no API (funded prop accounts, apps): send the order to a human and assume it was taken.

The bot books the trade at the current price with the instrument's fee, exactly as instructed. If the human
skips or changes a trade, the bot's books no longer match the account; correct them or start a new ledger.
"""

from __future__ import annotations

from survival.notify import Notifier
from survival.types import OrderRequest, OrderResult, Quote


class ManualBroker:
    name = "manual"

    def __init__(self, notifier: Notifier):
        self.notifier = notifier

    def submit(self, order: OrderRequest, quote: Quote) -> OrderResult:
        inst = order.instrument
        price = quote.ask if order.side == "buy" else quote.bid
        if price <= 0 or order.qty <= 0:
            return OrderResult("rejected", message="no price or zero size")
        self.notifier.send(
            f"PLACE BY HAND: {order.side.upper()} {order.qty:.6g} {inst.broker_id} at market (about {price:.6g}). "
            f"Reason: {order.reason}. The bot books it as filled now."
        )
        return OrderResult(
            "filled", order.qty, price, order.qty * price * inst.fee_rate,
            broker_order_id=f"manual-{order.client_id}", raw={"assumed": True},
        )

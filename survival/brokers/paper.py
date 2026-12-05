"""Paper fills at the touch, with the instrument's slippage and fee. Never contacts anyone."""

from __future__ import annotations

from survival.types import OrderRequest, OrderResult, Quote


class PaperBroker:
    name = "paper"

    def submit(self, order: OrderRequest, quote: Quote) -> OrderResult:
        inst = order.instrument
        if order.side == "buy":
            price = quote.ask * (1 + inst.slippage)
        else:
            price = quote.bid * (1 - inst.slippage)
        if price <= 0 or order.qty <= 0:
            return OrderResult("rejected", message="no price or zero size")
        return OrderResult("filled", order.qty, price, order.qty * price * inst.fee_rate, broker_order_id=f"paper-{order.client_id}")

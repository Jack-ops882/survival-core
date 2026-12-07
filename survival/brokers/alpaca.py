"""Alpaca: US stocks, ETFs (including gold, silver and oil ETFs) and crypto, through the Trading API v2.

Paper endpoint by default (ALPACA_PAPER=true). Market orders only. Crypto uses symbols like "BTC/USD" and
time_in_force "gtc"; stocks use "day" (required for fractional quantities). Shorting stocks needs a margin
account and whole shares (set qty_step = 1). Fees: stocks are commission-free; crypto fees are estimated from
the instrument's fee_rate.
Docs: https://docs.alpaca.markets/reference/postorder
"""

from __future__ import annotations

import time

import httpx

from survival.types import OrderRequest, OrderResult, Quote

PAPER = "https://paper-api.alpaca.markets"
LIVE = "https://api.alpaca.markets"


class AlpacaBroker:
    name = "alpaca"

    def __init__(self, key_id: str, secret: str, paper: bool = True, client: httpx.Client | None = None,
                 poll_seconds: float = 1.0, poll_attempts: int = 15, sleep=time.sleep):
        if not key_id or not secret:
            raise ValueError("Alpaca needs ALPACA_KEY_ID and ALPACA_SECRET_KEY")
        self.client = client or httpx.Client(
            base_url=PAPER if paper else LIVE,
            timeout=15,
            headers={"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret},
        )
        self.poll_seconds, self.poll_attempts, self.sleep = poll_seconds, poll_attempts, sleep

    def account(self) -> dict:
        r = self.client.get("/v2/account")
        r.raise_for_status()
        return r.json()

    def submit(self, order: OrderRequest, quote: Quote) -> OrderResult:
        inst = order.instrument
        body = {
            "symbol": inst.broker_id,
            "qty": f"{order.qty:.9f}".rstrip("0").rstrip("."),
            "side": order.side,
            "type": "market",
            "time_in_force": "gtc" if inst.asset_class == "crypto" else "day",
            "client_order_id": order.client_id[:128],
        }
        try:
            r = self.client.post("/v2/orders", json=body)
        except httpx.HTTPError as exc:
            return OrderResult("pending", message=f"request failed, outcome unknown: {type(exc).__name__}")
        if r.status_code == 429 or r.status_code >= 500:
            # The request may still have reached the order router: the outcome is unknown, not a rejection.
            return OrderResult("pending", message=f"HTTP {r.status_code}: outcome unknown, check the account")
        if r.status_code >= 400:
            return OrderResult("rejected", message=f"HTTP {r.status_code}: {r.text[:200]}")
        try:
            placed = r.json()
        except ValueError:
            return OrderResult("pending", message="unreadable order response; outcome unknown")
        order_id = placed.get("id", "")
        for _ in range(self.poll_attempts):
            status = placed.get("status")
            if status == "filled" or (status in {"canceled", "expired"} and float(placed.get("filled_qty") or 0) > 0):
                qty = float(placed.get("filled_qty") or 0)
                price = float(placed.get("filled_avg_price") or 0)
                if qty > 0 and price <= 0:
                    return OrderResult("pending", broker_order_id=order_id,
                                       message="filled without an average price; check it by hand", raw=placed)
                fee = qty * price * inst.fee_rate
                return OrderResult("filled", qty, price, fee, broker_order_id=order_id, raw=placed)
            if status in {"canceled", "expired", "rejected"}:
                return OrderResult("rejected", broker_order_id=order_id, message=str(status), raw=placed)
            self.sleep(self.poll_seconds)
            try:
                got = self.client.get(f"/v2/orders/{order_id}")
                got.raise_for_status()
                placed = got.json()
            except (httpx.HTTPError, ValueError):
                continue
        return OrderResult("pending", broker_order_id=order_id, message="not filled yet; check it by hand", raw=placed)

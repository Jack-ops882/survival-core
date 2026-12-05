"""Where the bot talks: the log always, Telegram when a token and chat id are set."""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger("survival")


class Notifier:
    def send(self, text: str) -> None:
        log.info("notify: %s", text.replace("\n", " | "))


class RecordingNotifier(Notifier):
    def __init__(self):
        self.messages: list[str] = []

    def send(self, text: str) -> None:
        self.messages.append(text)


class TelegramNotifier(Notifier):
    def __init__(self, token: str, chat_id: str, client: httpx.Client | None = None):
        self.token, self.chat_id = token, chat_id
        self.client = client or httpx.Client(timeout=15)

    def send(self, text: str) -> None:
        super().send(text)
        try:
            r = self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text[:4000], "disable_web_page_preview": True},
            )
            if r.status_code >= 400:
                log.warning("telegram HTTP %s", r.status_code)
        except httpx.HTTPError as exc:
            log.warning("telegram send failed: %s", type(exc).__name__)

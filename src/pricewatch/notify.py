"""Where alerts go."""

import os
from typing import Protocol

import httpx


class Notifier(Protocol):
    def send(self, text: str) -> None: ...


class Console:
    def send(self, text: str) -> None:
        print(text)


class Telegram:
    def __init__(self, token: str, chat_id: str, client: httpx.Client | None = None) -> None:
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = chat_id
        self._client = client or httpx.Client(timeout=15)

    def send(self, text: str) -> None:
        try:
            response = self._client.post(self._url, json={"chat_id": self._chat_id, "text": text})
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Telegram request failed: {type(exc).__name__}") from None
        if response.status_code != 200:
            # Do not use raise_for_status: its message contains the URL and so the token.
            raise RuntimeError(f"Telegram returned HTTP {response.status_code}")


def from_environment() -> Notifier:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    return Telegram(token, chat) if token and chat else Console()

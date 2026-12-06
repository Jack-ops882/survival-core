"""GET with backoff for public market-data endpoints: retries rate limits (429), 5xx and network errors."""

from __future__ import annotations

import time

import httpx

RETRY_STATUS = {429, 500, 502, 503, 504}


def get_json(client: httpx.Client, url: str, params: dict | None = None, attempts: int = 5, sleep=time.sleep,
             base_delay: float = 1.0) -> dict:
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            r = client.get(url, params=params)
            if r.status_code not in RETRY_STATUS:
                r.raise_for_status()
                return r.json()
            last = httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            retry_after = r.headers.get("retry-after")
            delay = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else base_delay * 2 ** attempt
        except httpx.TransportError as exc:
            last, delay = exc, base_delay * 2 ** attempt
        if attempt < attempts - 1:
            sleep(min(delay, 30.0))
    raise last  # type: ignore[misc]

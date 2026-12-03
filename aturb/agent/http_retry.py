"""Bounded retries for transient HTTP transport failures."""

from __future__ import annotations

import math
import urllib.error
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable

RETRYABLE_HTTP_STATUSES = frozenset(
    {429, 500, 502, 503, 504})  # starting default
MAX_HTTP_RETRIES = 5  # starting default
INITIAL_RETRY_DELAY_S = 2.0  # starting default
MAX_RETRY_DELAY_S = 60.0  # starting default

Transport = Callable[[str, dict[str, Any], dict[str, str], float], str]


def _retry_after_seconds(headers) -> float | None:
    """Return a bounded Retry-After delay, or None when it is unusable."""
    if headers is None:
        return None
    raw = ""
    for key, value in headers.items():
        if str(key).lower() == "retry-after":
            raw = str(value).strip()
            break
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        value = None
    if value is not None:
        if math.isfinite(value) and value >= 0.0:
            return min(value, MAX_RETRY_DELAY_S)
        return None
    try:
        parsed = parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        seconds = (parsed - datetime.now(timezone.utc)).total_seconds()
        return min(max(seconds, 0.0), MAX_RETRY_DELAY_S)
    except (TypeError, ValueError, OverflowError):
        return None


def _backoff_seconds(retry_idx: int) -> float:
    """Return the exponential delay for one zero-based retry index."""
    return min(INITIAL_RETRY_DELAY_S * (2 ** retry_idx), MAX_RETRY_DELAY_S)


def request_with_retries(
    transport: Transport,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
    max_retries: int,
    sleep_fn: Callable[[float], None],
) -> str:
    """Call a transport, retrying only transient failures inside this call."""
    retry_idx = 0
    while True:
        try:
            return transport(url, body, headers, timeout)
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP_STATUSES or retry_idx >= max_retries:
                raise
            delay = _retry_after_seconds(exc.headers)
            if delay is None:
                delay = _backoff_seconds(retry_idx)
            if not exc.closed:
                exc.close()
            sleep_fn(delay)
        except (urllib.error.URLError, TimeoutError):
            if retry_idx >= max_retries:
                raise
            sleep_fn(_backoff_seconds(retry_idx))
        retry_idx += 1

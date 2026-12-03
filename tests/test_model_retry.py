"""Tests for bounded transient HTTP retries in the model client."""

from __future__ import annotations

import json
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from io import BytesIO
from typing import Any

import pytest

from aturb.agent.http_retry import MAX_RETRY_DELAY_S
from aturb.agent.model import HttpModelClient
from aturb.agent.types import AgentError, ModelRequest


def _answer() -> str:
    return json.dumps({
        "choices": [{"message": {"content": "recovered"}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    })


def _message(value: str) -> Message:
    headers = Message()
    headers["Retry-After"] = value
    return headers


def _http_error(status: int, headers=None) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://example.invalid/chat/completions", status, "request failed",
        headers if headers is not None else Message(), BytesIO(b""))


class _SequenceTransport:
    def __init__(self, events: list[str | Exception]):
        self.events = list(events)
        self.calls = 0

    def __call__(
        self,
        url: str,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> str:
        self.calls += 1
        event = self.events.pop(0)
        if isinstance(event, Exception):
            raise event
        return event


def _run(events: list[str | Exception], sleeps: list[float], max_retries: int = 5):
    transport = _SequenceTransport(events)
    client = HttpModelClient(
        "https://example.invalid", "model", "key", 5.0, transport,
        max_retries=max_retries, sleep_fn=sleeps.append)
    request = ModelRequest(
        prompt="prompt", model="model", max_output_tokens=20)
    return client.complete(request), transport


def test_http_429_twice_then_success_uses_exponential_backoff():
    sleeps: list[float] = []

    response, transport = _run(
        [_http_error(429), _http_error(429), _answer()], sleeps)

    assert response.text == "recovered"
    assert transport.calls == 3
    assert sleeps == [2.0, 4.0]


@pytest.mark.parametrize("headers", [_message("7"), {"retry-after": "7"}])
def test_numeric_retry_after_is_honored_case_insensitively(headers):
    sleeps: list[float] = []

    response, _ = _run([_http_error(429, headers), _answer()], sleeps)

    assert response.text == "recovered"
    assert sleeps == [7.0]


def test_oversized_retry_after_is_clamped():
    sleeps: list[float] = []

    _run([_http_error(429, _message("999")), _answer()], sleeps)

    assert sleeps == [MAX_RETRY_DELAY_S]


@pytest.mark.parametrize("raw", ["nan", "inf", "-5", "garbage"])
def test_invalid_retry_after_falls_back_to_exponential_backoff(raw):
    sleeps: list[float] = []

    _run([_http_error(429, _message(raw)), _answer()], sleeps)

    assert sleeps == [2.0]


def test_http_date_retry_after_is_parsed_and_bounded():
    raw = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30))
    sleeps: list[float] = []

    _run([_http_error(429, _message(raw)), _answer()], sleeps)

    assert len(sleeps) == 1
    assert 0.0 <= sleeps[0] <= MAX_RETRY_DELAY_S


def test_http_503_then_success_retries_once():
    sleeps: list[float] = []

    response, transport = _run([_http_error(503), _answer()], sleeps)

    assert response.text == "recovered"
    assert transport.calls == 2
    assert sleeps == [2.0]


@pytest.mark.parametrize("failure", [urllib.error.URLError("down"), TimeoutError()])
def test_transient_network_failure_then_success(failure):
    sleeps: list[float] = []

    response, transport = _run([failure, _answer()], sleeps)

    assert response.text == "recovered"
    assert transport.calls == 2
    assert sleeps == [2.0]


@pytest.mark.parametrize("status", [400, 401])
def test_non_retryable_http_status_fails_immediately(status):
    sleeps: list[float] = []

    with pytest.raises(AgentError) as excinfo:
        _run([_http_error(status)], sleeps)

    assert str(status) in str(excinfo.value)
    assert sleeps == []


def test_exhausted_http_429_retries_raise_after_bounded_sleeps():
    sleeps: list[float] = []
    events = [_http_error(429) for _ in range(3)]

    with pytest.raises(AgentError) as excinfo:
        _run(events, sleeps, max_retries=2)

    assert "429" in str(excinfo.value)
    assert len(sleeps) == 2
    assert sleeps == [2.0, 4.0]

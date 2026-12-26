"""Tests for configurable timeout retries and reader timeout trace events."""

from __future__ import annotations

import urllib.error
from typing import Any

import pytest

from aturb.agent.model import HttpModelClient
from aturb.agent.spec_read import _call
from aturb.agent.trace import TraceRecorder
from aturb.agent.types import AgentError, ModelRequest


def _req() -> ModelRequest:
    return ModelRequest(prompt="read sheet", model="m-test", max_output_tokens=128)


def test_zero_timeout_retries_stops_on_first_timeout() -> None:
    calls = 0
    sleeps: list[float] = []

    def slow_transport(*_args: Any) -> str:
        nonlocal calls
        calls += 1
        raise TimeoutError("read timed out")

    client = HttpModelClient(
        "https://example.test/v1", "m", "k", timeout=600.0,
        transport=slow_transport, max_timeout_retries=0, sleep_fn=sleeps.append,
    )
    with pytest.raises(AgentError, match="timed out after 600.0 s"):
        client.complete(_req())
    assert calls == 1
    assert sleeps == []


def test_urlerror_wrapping_timeout_respects_zero_retries() -> None:
    calls = 0

    def slow_transport(*_args: Any) -> str:
        nonlocal calls
        calls += 1
        raise urllib.error.URLError(TimeoutError("socket timed out"))

    client = HttpModelClient(
        "https://example.test/v1", "m", "k", timeout=600.0,
        transport=slow_transport, max_timeout_retries=0, sleep_fn=lambda _: None,
    )
    with pytest.raises(AgentError, match="timed out after 600.0 s"):
        client.complete(_req())
    assert calls == 1


def test_from_settings_forwards_max_timeout_retries() -> None:
    settings = {
        "base_url": "https://example.test/v1",
        "model": "m",
        "provider": "openai_compatible",
        "request_timeout_s": 600.0,
        "max_timeout_retries": 0,
    }
    client = HttpModelClient.from_settings(settings, "k")
    assert client.timeout == 600.0
    assert client.max_timeout_retries == 0


def test_spec_reader_records_timeout_trace_event() -> None:
    events: list[dict[str, Any]] = []

    class _TimeoutClient:
        def complete(self, _request: ModelRequest):
            raise AgentError("model request timed out after 600.0 s")

    recorder = TraceRecorder(observer=events.append)
    with pytest.raises(AgentError, match="timed out"):
        _call(_TimeoutClient(), _req(), {}, (), recorder, 100, 1, 1)
    kinds = [e["kind"] for e in events]
    assert "timeout" in kinds
    timeout_ev = [e for e in events if e["kind"] == "timeout"][0]
    assert timeout_ev["status"] == "error"


def test_spec_reader_non_timeout_error_keeps_llm_response_kind() -> None:
    events: list[dict[str, Any]] = []

    class _ErrClient:
        def complete(self, _request: ModelRequest):
            raise AgentError("HTTP 503 Service Unavailable")

    recorder = TraceRecorder(observer=events.append)
    with pytest.raises(AgentError, match="503"):
        _call(_ErrClient(), _req(), {}, (), recorder, 100, 1, 1)
    assert [e["kind"] for e in events] == ["llm_request", "llm_response"]
    assert events[1]["status"] == "error"

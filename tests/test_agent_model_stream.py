"""Offline tests for the SSE stream reader and the streaming model client.

Every test uses fake streams, fake clocks and fake transports, so no test
touches the network and no test calls a provider.
"""

from __future__ import annotations

import json

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.http_stream import StreamTimeout, parse_sse_stream, read_sse_response
from aturb.agent.model import MAX_TIMEOUT_RETRIES, HttpModelClient
from aturb.agent.types import AgentError, ModelRequest

API_KEY = "test-key-must-not-be-logged"
BASE_URL = "https://example.invalid/v1"
MODEL = "some-model-id"


def _request() -> ModelRequest:
    """Return a model request for the tests."""
    return ModelRequest(prompt="Write one part file.", model=MODEL, max_output_tokens=256)


def _chunk(delta: dict, finish: str | None = None, usage: dict | None = None) -> str:
    """Return one SSE data line for a delta chunk."""
    payload: dict = {"choices": [{"delta": delta}]}
    if finish is not None:
        payload["choices"][0]["finish_reason"] = finish
    if usage is not None:
        payload["usage"] = usage
    return f"data: {json.dumps(payload)}"


def test_multi_chunk_sse_assembly():
    """Content, finish_reason, usage and [DONE] assemble into one payload."""
    lines = [
        ": keep-alive",
        "",
        _chunk({"content": "Hello"}),
        _chunk({"content": " world"}),
        _chunk({}, finish="stop", usage={
               "prompt_tokens": 12, "completion_tokens": 7}),
        "data: [DONE]",
        _chunk({"content": "ignored"}),
    ]
    payload = parse_sse_stream(
        lines, deadline=100.0, clock=lambda: 0.0, started=0.0)
    message = payload["choices"][0]["message"]
    assert message["content"] == "Hello world"
    assert payload["choices"][0]["finish_reason"] == "stop"
    assert payload["usage"] == {"prompt_tokens": 12, "completion_tokens": 7}


def test_reasoning_only_stream_tracks_reasoning_chars():
    """A reasoning-only stream yields empty content and the reasoning text."""
    lines = [
        _chunk({"reasoning_content": "think"}),
        _chunk({"reasoning": " more"}),
        _chunk({}, finish="length"),
        "data: [DONE]",
    ]
    payload = parse_sse_stream(
        lines, deadline=100.0, clock=lambda: 0.0, started=0.0)
    message = payload["choices"][0]["message"]
    assert message["content"] == ""
    assert message["reasoning_content"] == "think more"
    assert payload["choices"][0]["finish_reason"] == "length"


def test_mixed_reasoning_and_content_stream():
    """A mixed stream keeps both the reasoning and the content."""
    lines = [
        _chunk({"reasoning_content": "plan"}),
        _chunk({"content": "answer"}),
        _chunk({"reasoning_content": " done"}),
        _chunk({"content": " here"}),
        "data: [DONE]",
    ]
    payload = parse_sse_stream(
        lines, deadline=100.0, clock=lambda: 0.0, started=0.0)
    message = payload["choices"][0]["message"]
    assert message["content"] == "answer here"
    assert message["reasoning_content"] == "plan done"


def test_hard_deadline_aborts_a_trickling_stream():
    """A stream that never ends is aborted with the char-count diagnostic."""
    ticks = iter([0.0, 0.0, 1.0, 2.0, 3.0, 100.0])

    def clock() -> float:
        return next(ticks, 100.0)

    def lines():
        while True:
            yield _chunk({"reasoning_content": "abc"})

    with pytest.raises(StreamTimeout) as excinfo:
        parse_sse_stream(lines(), deadline=10.0, clock=clock, started=0.0)
    message = str(excinfo.value)
    assert "timed out after" in message
    assert "reasoning chars" in message
    assert "content chars" in message
    assert "15 reasoning chars" in message
    assert "0 content chars" in message


class _FakeResponse:
    """A fake HTTP response for the reader tests."""

    def __init__(self, body: bytes, content_type: str):
        self._body = body
        self.headers = {"Content-Type": content_type}
        self.closed = False

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        self.closed = True

    def __iter__(self):
        for line in self._body.splitlines(keepends=True):
            yield line


def test_non_sse_json_response_falls_back_to_plain_parsing():
    """A plain application/json response is parsed without SSE handling."""
    body = json.dumps({
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    }).encode()
    response = _FakeResponse(body, "application/json")
    payload = read_sse_response(response, 5.0)
    assert payload["choices"][0]["message"]["content"] == "ok"
    assert payload["usage"]["prompt_tokens"] == 1


def test_sse_response_reads_and_assembles():
    """An SSE response is assembled from its chunks."""
    body = (
        _chunk({"content": "ok"}) + "\n"
        + _chunk({}, finish="stop", usage={"prompt_tokens": 2,
                 "completion_tokens": 3}) + "\n"
        + "data: [DONE]\n"
    ).encode()
    response = _FakeResponse(body, "text/event-stream")
    payload = read_sse_response(response, 5.0)
    assert payload["choices"][0]["message"]["content"] == "ok"
    assert payload["usage"]["completion_tokens"] == 3


def test_from_settings_forwards_stream_flag():
    """from_settings forwards stream=True and stream=False."""
    settings = {"base_url": BASE_URL, "model": MODEL,
                "provider": "openai_compatible", "stream": True}
    client = HttpModelClient.from_settings(settings, API_KEY)
    assert client.stream is True
    settings["stream"] = False
    client = HttpModelClient.from_settings(settings, API_KEY)
    assert client.stream is False
    del settings["stream"]
    client = HttpModelClient.from_settings(settings, API_KEY)
    assert client.stream is False


def test_streaming_request_body_carries_stream_true():
    """A streaming client sends stream=true and stream_options."""
    client = HttpModelClient(BASE_URL, MODEL, API_KEY, stream=True)
    body = client._request_body(_request())
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}


def test_non_streaming_request_body_carries_stream_false():
    """A non-streaming client sends stream=false and no stream_options."""
    client = HttpModelClient(BASE_URL, MODEL, API_KEY, stream=False)
    body = client._request_body(_request())
    assert body["stream"] is False
    assert "stream_options" not in body


def test_config_rejects_non_bool_stream():
    """The configuration refuses a non-boolean stream flag."""
    with pytest.raises(AgentError):
        agent_settings({"agent": {"stream": "yes"}})


def test_streaming_deadline_timeout_uses_the_capped_retry_budget():
    """A streaming deadline timeout stops after 1 + MAX_TIMEOUT_RETRIES attempts."""
    calls = []

    def transport(url, body, headers, timeout):
        calls.append((url, body, headers, timeout))
        raise StreamTimeout(
            "timed out after 1.0 s (streamed 10 reasoning chars, 0 content chars)")

    client = HttpModelClient(BASE_URL, MODEL, API_KEY, timeout=5.0,
                             transport=transport, max_retries=5, stream=True)
    with pytest.raises(AgentError) as excinfo:
        client.complete(_request())
    assert len(calls) == 1 + MAX_TIMEOUT_RETRIES
    assert "timed out" in str(excinfo.value)
    assert "reasoning chars" in str(excinfo.value)

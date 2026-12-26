"""Tests for per-role extra_body passthrough and reasoning_chars tracking."""

from __future__ import annotations

import json
from typing import Any

from aturb.agent.config import agent_settings
from aturb.agent.http_stream import parse_sse_stream
from aturb.agent.model import HttpModelClient
from aturb.agent.types import ModelRequest


def _request() -> ModelRequest:
    return ModelRequest(prompt="build a plate", model="m-test", max_output_tokens=256)


def _response_json(
    content: str = "ok",
    reasoning_content: str | None = None,
    reasoning: str | None = None,
) -> str:
    msg: dict[str, Any] = {"content": content}
    if reasoning_content is not None:
        msg["reasoning_content"] = reasoning_content
    if reasoning is not None:
        msg["reasoning"] = reasoning
    return json.dumps({
        "choices": [{"message": msg, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    })


def test_extra_body_omitted_when_empty() -> None:
    seen: list[dict[str, Any]] = []

    def transport(url, body, headers, timeout):
        seen.append(body)
        return _response_json()

    client = HttpModelClient("https://example.test/v1", "m", "k", transport=transport)
    client.complete(_request())
    assert set(seen[0]) == {"model", "messages", "max_tokens", "stream"}


def test_extra_body_forwarded_and_reserved_keys_skipped() -> None:
    seen: list[dict[str, Any]] = []

    def transport(url, body, headers, timeout):
        seen.append(body)
        return _response_json()

    extra = {
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_budget": 128,
        "model": "hijack",
        "messages": [],
        "max_tokens": 1,
        "stream": True,
        "stream_options": {},
    }
    client = HttpModelClient(
        "https://example.test/v1", "m", "k", transport=transport, extra_body=extra,
    )
    client.complete(_request())
    body = seen[0]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["reasoning_budget"] == 128
    assert body["model"] == "m-test"
    assert body["max_tokens"] == 256
    assert body["stream"] is False
    assert "stream_options" not in body


def test_from_settings_forwards_extra_body() -> None:
    seen: list[dict[str, Any]] = []

    def transport(url, body, headers, timeout):
        seen.append(body)
        return _response_json()

    settings = agent_settings({
        "agent": {
            "base_url": "https://example.test/v1",
            "model": "m",
            "stream": False,
            "extra_body": {"reasoning_budget": 64},
        }
    })
    client = HttpModelClient.from_settings(settings, "k", transport=transport)
    client.complete(_request())
    assert seen[0]["reasoning_budget"] == 64


def test_reasoning_chars_and_content_chars_non_streaming() -> None:
    def transport(url, body, headers, timeout):
        return _response_json(content="hello", reasoning_content="think123")

    client = HttpModelClient("https://example.test/v1", "m", "k", transport=transport)
    resp = client.complete(_request())
    assert resp.reasoning_chars == len("think123")
    assert resp.content_chars == len("hello")


def test_reasoning_chars_streaming_payload() -> None:
    sse_lines = [
        'data: {"choices":[{"delta":{"reasoning_content":"abc"}}]}\n',
        'data: {"choices":[{"delta":{"reasoning_content":"de","content":"hi"}}]}\n',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
        '"usage":{"prompt_tokens":5,"completion_tokens":7}}\n',
        "data: [DONE]\n",
    ]
    assembled = parse_sse_stream(sse_lines, deadline=10.0, clock=lambda: 0.0)

    def transport(url, body, headers, timeout):
        return json.dumps(assembled)

    client = HttpModelClient(
        "https://example.test/v1", "m", "k", transport=transport, stream=True,
    )
    resp = client.complete(_request())
    assert resp.reasoning_chars == 5
    assert resp.content_chars == 2

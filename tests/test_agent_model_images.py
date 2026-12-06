"""Tests for the multimodal request body of the model client.

The client is tested with fake transports, so no test touches the network.
The tests check that a request without images keeps the exact body it had
before images existed, and that a request with images carries one text part
followed by one image part per image, in order.
"""

from __future__ import annotations

import base64
import json
import urllib.error
from email.message import Message
from io import BytesIO
from typing import Any

import pytest

from aturb.agent.model import HttpModelClient
from aturb.agent.types import AgentError, ImageInput, ModelRequest

API_KEY = "test-key-must-not-be-logged"
BASE_URL = "https://example.invalid/v1"
MODEL = "some-model-id"
PROMPT = "Describe this shape."
PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png-bytes"
JPEG_BYTES = b"\xff\xd8\xff\xe0fake-jpeg-bytes"


def _answer(text: str = "the answer") -> str:
    return json.dumps({
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 7},
    })


class _FakeTransport:
    """A transport that records the call and returns a canned answer."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any],
                               dict[str, str], float]] = []

    def __call__(
        self,
        url: str,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> str:
        self.calls.append((url, body, headers, timeout))
        return self.answer


def _client(transport) -> HttpModelClient:
    return HttpModelClient(
        base_url=BASE_URL,
        model=MODEL,
        api_key=API_KEY,
        timeout=5.0,
        transport=transport,
    )


def _request(images: tuple[ImageInput, ...] = ()) -> ModelRequest:
    return ModelRequest(
        prompt=PROMPT, model=MODEL, max_output_tokens=256, images=images)


def test_request_without_images_keeps_the_plain_string_content():
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request())

    body = transport.calls[0][1]
    assert body["messages"] == [{"role": "user", "content": PROMPT}]


def test_request_with_one_image_carries_text_then_image_part():
    transport = _FakeTransport(_answer())
    client = _client(transport)
    image = ImageInput(media_type="image/png", data=PNG_BYTES)

    client.complete(_request((image,)))

    content = transport.calls[0][1]["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": PROMPT}
    assert content[1]["type"] == "image_url"
    url = content[1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == PNG_BYTES


def test_request_with_two_images_keeps_the_order():
    transport = _FakeTransport(_answer())
    client = _client(transport)
    first = ImageInput(media_type="image/png", data=PNG_BYTES, label="a")
    second = ImageInput(media_type="image/jpeg", data=JPEG_BYTES, label="b")

    client.complete(_request((first, second)))

    content = transport.calls[0][1]["messages"][0]["content"]
    assert [part["type"] for part in content] == [
        "text", "image_url", "image_url"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert content[2]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert base64.b64decode(
        content[1]["image_url"]["url"].split(",", 1)[1]) == PNG_BYTES
    assert base64.b64decode(
        content[2]["image_url"]["url"].split(",", 1)[1]) == JPEG_BYTES


def test_error_message_never_carries_the_base64_payload():
    def failing_transport(url, body, headers, timeout):
        raise urllib.error.HTTPError(
            url, 500, "Server Error", Message(), BytesIO(b""))

    client = _client(failing_transport)
    image = ImageInput(media_type="image/png", data=PNG_BYTES)

    with pytest.raises(AgentError) as excinfo:
        client.complete(_request((image,)))

    encoded = base64.b64encode(PNG_BYTES).decode("ascii")
    assert encoded not in str(excinfo.value)
    assert "data:image/png;base64" not in str(excinfo.value)

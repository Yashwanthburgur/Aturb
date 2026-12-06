"""Tests for the image inputs of the agent boundary."""

from __future__ import annotations

from pathlib import Path

import pytest

import aturb.agent.run as run_module
from aturb.agent.config import agent_settings
from aturb.agent.run import (
    estimate_input_tokens,
    estimate_request_tokens,
    run_agent,
)
from aturb.agent.types import ImageInput, ModelRequest, ModelResponse
from aturb.packs import load_manifest

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_DIR = REPO_ROOT / "evals" / "tasks" / "plate_2holes"
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")

PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png-bytes"
JPEG_BYTES = b"\xff\xd8\xff\xe0fake-jpeg-bytes"


def test_image_input_accepts_png():
    image = ImageInput(media_type="image/png", data=PNG_BYTES)

    assert image.media_type == "image/png"
    assert image.data == PNG_BYTES
    assert image.label == ""


def test_image_input_accepts_jpeg_with_label():
    image = ImageInput(media_type="image/jpeg", data=JPEG_BYTES, label="front")

    assert image.media_type == "image/jpeg"
    assert image.label == "front"


def test_image_input_rejects_unknown_media_type():
    with pytest.raises(ValueError, match="media_type"):
        ImageInput(media_type="image/gif", data=PNG_BYTES)


def test_image_input_rejects_empty_data():
    with pytest.raises(ValueError, match="data"):
        ImageInput(media_type="image/png", data=b"")


def test_image_input_is_frozen():
    image = ImageInput(media_type="image/png", data=PNG_BYTES)

    with pytest.raises(AttributeError):
        image.label = "other"  # type: ignore[misc]


def test_model_request_defaults_to_no_images():
    request = ModelRequest(prompt="p", model="m", max_output_tokens=16)

    assert request.images == ()


def test_model_request_carries_images_in_order():
    first = ImageInput(media_type="image/png", data=PNG_BYTES, label="a")
    second = ImageInput(media_type="image/jpeg", data=JPEG_BYTES, label="b")

    request = ModelRequest(
        prompt="p", model="m", max_output_tokens=16, images=(first, second))

    assert request.images == (first, second)


def test_estimate_request_tokens_without_images_matches_text_estimate():
    request = ModelRequest(prompt="hello world",
                           model="m", max_output_tokens=16)

    assert estimate_request_tokens(
        request) == estimate_input_tokens("hello world")


def test_estimate_request_tokens_adds_image_tokens():
    images = (
        ImageInput(media_type="image/png", data=PNG_BYTES),
        ImageInput(media_type="image/jpeg", data=JPEG_BYTES),
    )
    request = ModelRequest(
        prompt="hello world", model="m", max_output_tokens=16, images=images)

    assert estimate_request_tokens(request, image_token_estimate=1500) == (
        estimate_input_tokens("hello world") + 3000)


def test_estimate_request_tokens_uses_the_config_default():
    request = ModelRequest(
        prompt="hello world", model="m", max_output_tokens=16,
        images=(ImageInput(media_type="image/png", data=PNG_BYTES),))

    assert estimate_request_tokens(request) == (
        estimate_input_tokens("hello world") + 1500)


def test_image_token_estimate_is_in_the_agent_defaults():
    assert agent_settings({})["image_token_estimate"] == 1500


class _FakeClient:
    """A client that records the request and returns a canned answer."""

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(text="# candidate\n", input_tokens=10,
                             output_tokens=5)


def test_cap_refusal_triggered_by_images_alone(tmp_path, monkeypatch):
    """A prompt that fits the cap is refused when images push it over."""
    real_request = run_module.ModelRequest

    def request_with_image(**kwargs):
        return real_request(
            **kwargs,
            images=(ImageInput(media_type="image/png", data=PNG_BYTES),),
        )

    monkeypatch.setattr(run_module, "ModelRequest", request_with_image)
    client = _FakeClient()
    settings = {**agent_settings({}), "max_input_tokens": 10_000,
                "image_token_estimate": 20_000}

    run = run_agent(TASK_DIR, client, settings, STUB_PACK, tmp_path)

    assert run.status == "error"
    assert "token" in run.error
    assert client.requests == []

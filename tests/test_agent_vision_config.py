"""Tests for the [agent.vision] role of the configuration."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings, vision_settings
from aturb.agent.model import vision_client_from_config
from aturb.agent.types import AgentError

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_TOML = REPO_ROOT / "aturb.example.toml"

BASE_AGENT = {
    "provider": "openai_compatible",
    "model": "text-model",
    "base_url": "https://text.example.invalid/v1",
    "api_key_env": "TEXT_KEY",
    "max_input_tokens": 20000,
    "max_output_tokens": 8000,
    "max_cost_usd": 0.50,
}


def _cfg(vision: dict | None = None) -> dict:
    agent = dict(BASE_AGENT)
    if vision is not None:
        agent["vision"] = vision
    return {"agent": agent}


def test_absent_vision_section_falls_back_to_agent():
    settings = vision_settings(_cfg())

    assert settings["model"] == "text-model"
    assert settings["base_url"] == "https://text.example.invalid/v1"
    assert settings["api_key_env"] == "TEXT_KEY"
    assert settings["max_input_tokens"] == 20000
    assert settings["max_output_tokens"] == 8000
    assert settings["max_cost_usd"] == 0.50
    assert settings["request_timeout_s"] == 300.0
    assert settings["provider"] == "openai_compatible"


def test_absent_vision_section_marks_every_source_as_agent():
    settings = vision_settings(_cfg())

    assert set(settings["sources"]) == set(
        agent_settings({"agent": BASE_AGENT}))
    assert set(settings["sources"].values()) == {"agent"}


def test_partial_override_keeps_the_rest_from_agent():
    settings = vision_settings(
        _cfg({"model": "vision-model", "max_cost_usd": 1.5}))

    assert settings["model"] == "vision-model"
    assert settings["max_cost_usd"] == 1.5
    assert settings["base_url"] == "https://text.example.invalid/v1"
    assert settings["api_key_env"] == "TEXT_KEY"
    assert settings["max_input_tokens"] == 20000


def test_sources_track_the_override_per_key():
    settings = vision_settings(_cfg({"model": "vision-model"}))

    assert settings["sources"]["model"] == "agent.vision"
    assert settings["sources"]["base_url"] == "agent"
    assert settings["sources"]["api_key_env"] == "agent"
    assert settings["sources"]["max_cost_usd"] == "agent"


def test_every_vision_key_can_be_overridden():
    vision = {
        "provider": "other_provider",
        "model": "vision-model",
        "base_url": "https://vision.example.invalid/v1",
        "api_key_env": "VISION_KEY",
        "max_input_tokens": 1000,
        "max_output_tokens": 500,
        "max_cost_usd": 2.0,
        "request_timeout_s": 450.0,
    }
    settings = vision_settings(_cfg(vision))

    for key, value in vision.items():
        assert settings[key] == value
        assert settings["sources"][key] == "agent.vision"


def test_non_table_vision_section_is_refused():
    with pytest.raises(AgentError, match="agent.vision"):
        vision_settings({"agent": {**BASE_AGENT, "vision": "not-a-table"}})


def test_vision_client_uses_the_vision_role(monkeypatch):
    monkeypatch.setenv("VISION_KEY", "vision-secret")
    cfg = _cfg({"model": "vision-model", "api_key_env": "VISION_KEY",
                "base_url": "https://vision.example.invalid/v1"})

    client = vision_client_from_config(cfg)

    assert client.model == "vision-model"
    assert client.base_url == "https://vision.example.invalid/v1"
    assert client.api_key == "vision-secret"


def test_vision_client_falls_back_to_agent_key(monkeypatch):
    monkeypatch.setenv("TEXT_KEY", "text-secret")
    monkeypatch.delenv("VISION_KEY", raising=False)

    client = vision_client_from_config(_cfg())

    assert client.api_key == "text-secret"


def test_vision_client_missing_key_raises_agent_error(monkeypatch):
    monkeypatch.delenv("TEXT_KEY", raising=False)

    with pytest.raises(AgentError, match="TEXT_KEY"):
        vision_client_from_config(_cfg())


def test_example_config_parses_and_resolves():
    with EXAMPLE_TOML.open("rb") as handle:
        cfg = tomllib.load(handle)

    settings = vision_settings(cfg)

    assert settings["sources"]
    assert set(settings["sources"].values()) == {"agent"}

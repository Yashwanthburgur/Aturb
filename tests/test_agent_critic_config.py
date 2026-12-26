"""Offline tests for bounded visual-critic configuration."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from aturb.agent.config import (
    configured_critic,
    critic_settings,
    has_explicit_vision_config,
)
from aturb.agent.types import AgentError

EXAMPLE = Path(__file__).resolve().parents[1] / "aturb.example.toml"


def test_critic_defaults_reflect_the_passed_phase22_gate():
    assert critic_settings({}) == {
        "enabled": True,
        "auto_repair": False,
        "max_repairs_per_step": 1,
        "construction_budget_factor": 1.0,
    }


def test_critic_overrides_are_supported():
    cfg = {"agent": {"critic": {
        "enabled": False, "auto_repair": False, "max_repairs_per_step": 0,
        "construction_budget_factor": 0.5,
    }}}
    assert critic_settings(cfg) == {
        "enabled": False, "auto_repair": False, "max_repairs_per_step": 0,
        "construction_budget_factor": 0.5,
    }


@pytest.mark.parametrize("section", [
    {"enabled": "yes"}, {"auto_repair": 1}, {"max_repairs_per_step": 2},
    {"max_repairs_per_step": True}, {"construction_budget_factor": 0},
])
def test_invalid_critic_values_are_refused(section):
    with pytest.raises(AgentError):
        critic_settings({"agent": {"critic": section}})


def test_explicit_vision_config_requires_a_nonempty_role_key():
    assert has_explicit_vision_config({}) is False
    assert has_explicit_vision_config({"agent": {"vision": {}}}) is False
    assert has_explicit_vision_config(
        {"agent": {"vision": {"model": "  "}}}) is False
    for key in ("model", "provider", "base_url"):
        assert has_explicit_vision_config(
            {"agent": {"vision": {key: "configured"}}}) is True


def test_default_client_creation_is_safe_for_text_only_config():
    client, options = configured_critic({"agent": {"model": "text-only"}})
    assert client is None
    assert options["enabled"] is True


def test_explicit_client_creation_uses_agent_fallback(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(
        "aturb.agent.model.vision_client_from_config", lambda cfg: sentinel)
    client, options = configured_critic(
        {"agent": {"model": "multimodal"}}, explicit=True)
    assert client is sentinel
    assert options["model"] == "multimodal"
    assert options["enabled"] is True


def test_example_config_loads_with_critic_defaults():
    with EXAMPLE.open("rb") as handle:
        cfg = tomllib.load(handle)
    assert critic_settings(cfg)["auto_repair"] is False
    assert has_explicit_vision_config(cfg) is False

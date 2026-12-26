"""The settings of the agent.

The settings come from the ``[agent]`` section of the configuration file. The
API key is not one of them: the section names an environment variable and the
key is read from the environment, so the key never enters the configuration
file and never enters the repository.

The provider, the model and the endpoint are configuration, not code. Nothing
here knows a particular provider.

The reasoning effort is optional. It is one word, such as ``low``, ``medium``,
``high`` or ``none``, and an empty string means the request carries no
reasoning effort at all.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from aturb.agent.types import AgentError
from aturb.config import ConfigError


class AgentConfigError(AgentError, ConfigError):
    """Raised when an agent setting cannot be used.

    It is an ``AgentError`` and a ``ConfigError`` at once, so every path that
    catches one of them catches this one too.
    """


DEFAULTS: dict[str, object] = {
    "provider": "openai_compatible",  # starting default
    "model": "",  # starting default
    "base_url": "",  # starting default
    "api_key_env": "ATURB_AGENT_API_KEY",  # starting default
    "max_input_tokens": 20000,  # starting default
    "max_output_tokens": 8000,  # starting default
    "max_cost_usd": 0.50,  # starting default
    "max_attempts": 3,  # starting default
    "max_total_cost_usd": 0.75,  # starting default
    "max_total_input_tokens": 60_000,  # starting default
    "max_total_output_tokens": 24_000,  # starting default
    "input_price_per_mtok": 0.0,  # starting default
    "output_price_per_mtok": 0.0,  # starting default
    "timeout_s": 120,  # starting default
    "request_timeout_s": 300.0,  # starting default
    "reasoning_effort": "",  # starting default
    "image_token_estimate": 1500,  # starting default
    "render_views": True,  # starting default
    "stream": True,  # starting default
    "extra_body": {},  # starting default
}


CRITIC_DEFAULTS: dict[str, object] = {
    "enabled": True,  # starting default
    "auto_repair": False,  # starting default; ADR-0025 until clean-control FP rate <= 0.05
    "max_repairs_per_step": 1,  # starting default
    "construction_budget_factor": 1.0,  # starting default
}


LOOP_LIMITS = (
    "max_attempts", "max_total_cost_usd", "max_total_input_tokens",
    "max_total_output_tokens",
)


def agent_settings(cfg: dict) -> dict:
    """Return the agent settings of a configuration, with the defaults filled in.

    Only the supported settings are returned. A key that the section does not
    name keeps its default, and a key that the section names is taken as it
    stands.
    """
    section = cfg.get("agent", {})
    if not isinstance(section, dict):
        raise AgentError(
            "the 'agent' section of the configuration is not a table")
    settings = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in section:
            settings[key] = section[key]
    _validate_loop_limits(settings)
    _validate_request_timeout(settings)
    _validate_stream(settings)
    settings["reasoning_effort"] = _reasoning_effort(
        settings["reasoning_effort"])
    settings["extra_body"] = _extra_body(settings["extra_body"])
    return settings


def _validate_loop_limits(settings: dict) -> None:
    """Refuse non-numeric or negative cumulative bounds before a run starts."""
    for key in LOOP_LIMITS:
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AgentError(f"the agent setting {key!r} must be a number")
        minimum = 1 if key == "max_attempts" else 0
        if value < minimum:
            raise AgentError(
                f"the agent setting {key!r} must be at least {minimum}")


def _validate_request_timeout(settings: dict) -> None:
    """Require a positive numeric HTTP request timeout."""
    value = settings["request_timeout_s"]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AgentError(
            "the agent setting 'request_timeout_s' must be a number")
    if value <= 0:
        raise AgentError(
            "the agent setting 'request_timeout_s' must be greater than 0")


def _validate_stream(settings: dict) -> None:
    """Require a boolean stream flag."""
    value = settings["stream"]
    if not isinstance(value, bool):
        raise AgentError("the agent setting 'stream' must be a boolean")


def _extra_body(value: object) -> dict:
    """Return the extra body of the settings, or refuse the value.

    The extra body must be a dict with non-empty string keys, and it may not
    hold any of the reserved keys the client sets itself. A fresh copy is
    returned so DEFAULTS is never mutated.
    """
    if not isinstance(value, dict):
        raise AgentConfigError(
            "the agent setting 'extra_body' must be a table")
    for key in value:
        if not isinstance(key, str) or not key:
            raise AgentConfigError(
                "the agent setting 'extra_body' must have non-empty string keys")
    reserved = {"model", "messages", "max_tokens", "stream", "stream_options"}
    for key in value:
        if key in reserved:
            raise AgentConfigError(
                f"the agent setting 'extra_body' must not hold the reserved key {key!r}")
    return dict(value)


def _reasoning_effort(value: object) -> str:
    """Return the reasoning effort of the settings, or refuse the value.

    The effort is optional, so an empty string means the request carries no
    reasoning effort at all. The value is stored stripped, so the effort is
    one word. A value that is not text, or that holds whitespace, is refused.
    """
    if not isinstance(value, str):
        raise AgentConfigError(
            "the agent setting 'reasoning_effort' must be a string")
    stripped = value.strip()
    if not stripped:
        if value:
            raise AgentConfigError(
                "the agent setting 'reasoning_effort' must not hold whitespace")
        return ""
    if any(character.isspace() for character in stripped):
        raise AgentConfigError(
            "the agent setting 'reasoning_effort' must not hold whitespace")
    return stripped


def critic_settings(cfg: dict) -> dict:
    """Return validated bounded-critic options from ``[agent.critic]``."""
    agent = cfg.get("agent", {})
    if not isinstance(agent, dict):
        raise AgentError(
            "the 'agent' section of the configuration is not a table")
    section = agent.get("critic", {})
    if not isinstance(section, dict):
        raise AgentError(
            "the 'agent.critic' section of the configuration is not a table")
    settings = dict(CRITIC_DEFAULTS)
    for key in CRITIC_DEFAULTS:
        if key in section:
            settings[key] = section[key]
    for key in ("enabled", "auto_repair"):
        if not isinstance(settings[key], bool):
            raise AgentError(f"the critic setting {key!r} must be a boolean")
    repairs = settings["max_repairs_per_step"]
    if isinstance(repairs, bool) or not isinstance(repairs, int) or not 0 <= repairs <= 1:
        raise AgentError(
            "the critic setting 'max_repairs_per_step' must be 0 or 1")
    factor = settings["construction_budget_factor"]
    if isinstance(factor, bool) or not isinstance(factor, (int, float)) or factor <= 0:
        raise AgentError(
            "the critic setting 'construction_budget_factor' must be positive")
    return settings


def has_explicit_vision_config(cfg: dict) -> bool:
    """True when a non-empty vision model, provider or endpoint is explicit."""
    agent = cfg.get("agent", {})
    vision = agent.get("vision", {}) if isinstance(agent, dict) else {}
    if not isinstance(vision, dict):
        return False
    return any(key in vision and str(vision[key]).strip()
               for key in ("model", "provider", "base_url"))


def configured_critic(cfg: dict, *, explicit: bool = False):
    """Return an optional vision client and its merged role/critic settings."""
    options = critic_settings(cfg)
    if explicit:
        options["enabled"] = True
    if not options["enabled"] or not (explicit or has_explicit_vision_config(cfg)):
        return None, options
    from aturb.agent.model import vision_client_from_config
    client = vision_client_from_config(cfg)
    return client, {**vision_settings(cfg), **options}


VISION_KEYS = (
    "provider",
    "model",
    "base_url",
    "api_key_env",
    "max_input_tokens",
    "max_output_tokens",
    "max_cost_usd",
    "request_timeout_s",
    "stream",
    "reasoning_effort",
    "extra_body",
)

READER_DEFAULT_TIMEOUT_S = 600.0  # starting default
READER_DEFAULT_MAX_TIMEOUT_RETRIES = 0  # starting default


def vision_settings(cfg: dict) -> dict:
    """Return the settings of the vision role, with the agent defaults filled in.

    The vision role starts from the resolved ``[agent]`` settings and
    overrides any of ``provider``, ``model``, ``base_url``, ``api_key_env``,
    ``max_input_tokens``, ``max_output_tokens`` and ``max_cost_usd`` that the
    ``[agent.vision]`` section names. Every other key keeps the ``[agent]``
    value. The returned dict carries a ``sources`` mapping that records, for
    every key, whether it came from ``agent`` or from ``agent.vision``, so a
    diagnostic can say where each value came from.
    """
    section = cfg.get("agent", {})
    if not isinstance(section, dict):
        raise AgentError(
            "the 'agent' section of the configuration is not a table")
    vision = section.get("vision", {})
    if not isinstance(vision, dict):
        raise AgentError(
            "the 'agent.vision' section of the configuration is not a table")
    merged = {key: value for key, value in section.items()
              if key not in {"vision", "critic", "reader"}}
    for key in VISION_KEYS:
        if key in vision:
            merged[key] = vision[key]
    settings = agent_settings({"agent": merged})
    settings["sources"] = {
        key: ("agent.vision" if key in vision else "agent")
        for key in settings
    }
    return settings


def reader_settings(cfg: dict) -> dict:
    """Return settings for the drawing-reader role.

    Inherits ``[agent.vision]`` and ``[agent]``, overrides keys named in
    ``[agent.reader]``, defaults ``request_timeout_s`` to 600 s when neither
    ``[agent.vision]`` nor ``[agent.reader]`` sets it, and defaults
    ``max_timeout_retries`` to 0 so a timed-out read is not retried blindly.
    """
    base = vision_settings(cfg)
    agent = cfg.get("agent", {})
    reader = agent.get("reader", {})
    if not isinstance(reader, dict):
        raise AgentError(
            "the 'agent.reader' section of the configuration is not a table")
    merged = {key: value for key, value in base.items() if key != "sources"}
    sources = dict(base["sources"])
    if sources.get("request_timeout_s") != "agent.vision":
        merged["request_timeout_s"] = READER_DEFAULT_TIMEOUT_S
        sources["request_timeout_s"] = "reader.default"
    for key in VISION_KEYS:
        if key in reader:
            merged[key] = reader[key]
            sources[key] = "agent.reader"
    if "timeout_s" in reader and "request_timeout_s" not in reader:
        merged["request_timeout_s"] = reader["timeout_s"]
        sources["request_timeout_s"] = "agent.reader"
    settings = agent_settings({"agent": merged})
    retries = reader.get("max_timeout_retries",
                         READER_DEFAULT_MAX_TIMEOUT_RETRIES)
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise AgentError(
            "the reader setting 'max_timeout_retries' must be a non-negative integer")
    settings["max_timeout_retries"] = retries
    sources["max_timeout_retries"] = (
        "agent.reader" if "max_timeout_retries" in reader else "reader.default")
    settings["sources"] = sources
    return settings


def read_api_key(settings: dict, env: Mapping[str, str] | None = None) -> str:
    """Return the API key that the settings name, read from the environment.

    The key is never read from the configuration and never appears in an error
    message: the message names the environment variable, not its value.
    """
    name = settings.get("api_key_env", "")
    if not isinstance(name, str) or not name:
        raise AgentError(
            "the agent settings do not name an environment variable for the API key")
    source = os.environ if env is None else env
    key = source.get(name, "")
    if not key:
        raise AgentError(
            f"the environment variable {name} is not set or is empty")
    return key

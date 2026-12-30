"""Safe BYOK settings and probe endpoints of the viewer (P28-01).

The configuration only names the environment variable holding the API key;
the key is never accepted, stored or answered, and every message is redacted.
"""

from __future__ import annotations

import json
import os
import re
import time
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from aturb.agent.config import CRITIC_DEFAULTS, DEFAULTS, agent_settings, critic_settings
from aturb.config import ENV_VAR_NAME, LOCAL_CONFIG_NAME
from clients.viewer.generate_api import validate_local_request
from clients.viewer.http_utils import REDACTED, ApiError, read_json_object

SETTINGS_PATH = "/api/settings"
SETTINGS_PREFIX = "/api/settings/"
PROBE_PATH = "/api/settings/probe"
PROBE_TIMEOUT_S = 10.0  # starting default
ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
ENV_NAME_MESSAGE = "the api_key_env must be an environment variable name"
SECRET_FIELDS_MESSAGE = ("raw API keys are not accepted; "
                         "set api_key_env to an environment variable name")
FORBIDDEN_SECRET_KEYS = frozenset({
    "api_key", "apikey", "key", "secret", "api_secret", "token", "access_token",
    "password", "authorization", "bearer",
})
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_API_KEY_ENV = "ATURB_AGENT_API_KEY"  # starting default
FIELD_SPECS = (
    ("provider", "text"), ("model", "text"), ("api_key_env", "text"),
    ("reasoning_effort", "text"), ("request_timeout_s", "number"),
    ("max_attempts", "int"), ("max_cost_usd", "number"),
    ("max_total_cost_usd", "number"), ("render_views", "bool"), ("stream", "bool"),
    ("critic_enabled", "bool"), ("critic_auto_repair", "bool"),
)
VALIDATORS = {
    "text": lambda v: isinstance(v, str), "bool": lambda v: isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0,
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 1,
}


def _require_local(handler) -> None:
    headers = handler.headers
    reason = validate_local_request(headers.get("Host"), headers.get("Origin"),
                                    handler.viewer.bound_port)
    if reason is not None:
        raise ApiError(403, reason)


def _read_json_object(handler, optional: bool = False) -> dict:
    raw = handler.headers.get("Content-Length") if optional else "1"
    if raw is None or raw.strip() in ("", "0"):
        return {}
    return read_json_object(handler.headers, handler.rfile)


def _reject_secret_fields(payload: dict) -> None:
    stack = [payload]
    while stack:
        for key, value in stack.pop().items():
            if str(key).lower() in FORBIDDEN_SECRET_KEYS:
                raise ApiError(400, SECRET_FIELDS_MESSAGE)
            if isinstance(value, dict):
                stack.append(value)


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, REDACTED) if secret else text


def _is_local_url(url: str) -> bool:
    try:
        return urlsplit(url).hostname in LOCAL_HOSTS
    except ValueError:
        return False


def _validate_base_url(url: str, *, required: bool = False) -> str:
    cleaned = str(url or "").strip()
    if not cleaned and not required:
        return ""
    try:
        split = urlsplit(cleaned)
        good = split.scheme in ("http", "https") and bool(split.hostname)
    except ValueError:
        good = False
    if not cleaned or not good:
        raise ApiError(400, "the base_url must be an http:// or https:// URL")
    return cleaned


def _resolve_config_path(viewer) -> Path:
    explicit = getattr(viewer, "config_path", None)
    if explicit is not None:
        return Path(explicit)
    from_env = os.environ.get(ENV_VAR_NAME)
    if from_env and Path(from_env).is_file():
        return Path(from_env)
    cwd = Path.cwd() / LOCAL_CONFIG_NAME
    if cwd.is_file():
        return cwd
    root = Path(viewer.workspace.history_root or viewer.workspace.root)
    return root / LOCAL_CONFIG_NAME


def _read_config(config_path: Path) -> dict:
    try:
        with config_path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def build_settings_payload(config_path: Path) -> dict:
    cfg = _read_config(config_path)
    try:
        agent, critic = agent_settings(cfg), critic_settings(cfg)
    except Exception:
        section = cfg.get("agent") if isinstance(
            cfg.get("agent"), dict) else {}
        raw = section.get("critic") if isinstance(
            section.get("critic"), dict) else {}
        agent = dict(DEFAULTS) | {k: section[k]
                                  for k in DEFAULTS if k in section}
        critic = dict(CRITIC_DEFAULTS) | {
            k: raw[k] for k in CRITIC_DEFAULTS if k in raw}
    api_key_env = str(agent.get("api_key_env") or DEFAULT_API_KEY_ENV)
    base_url = str(agent.get("base_url") or "").strip()
    model = str(agent.get("model") or "").strip()
    api_key_present = bool(os.environ.get(api_key_env, "").strip())
    is_local = _is_local_url(base_url)
    missing = [name for name, ok in (("base_url", base_url), ("model", model),
               (api_key_env, is_local or api_key_present)) if not ok]
    payload = {key: agent.get(key) for key in
               ("reasoning_effort", "request_timeout_s", "max_attempts",
                "max_cost_usd", "max_total_cost_usd", "render_views", "stream")}
    payload.update({
        "config_path": str(config_path), "config_exists": config_path.is_file(),
        "provider": str(agent.get("provider") or ""), "model": model,
        "base_url": base_url, "api_key_env": api_key_env,
        "api_key_present": api_key_present, "is_local_endpoint": is_local,
        "critic_enabled": critic.get("enabled"), "critic_auto_repair": critic.get("auto_repair"),
        "missing_fields": missing, "configured": not missing,
        "needs_setup": bool(missing),
    })
    return payload


def _toml_dump(data: dict, prefix: str = "") -> str:
    def value(item: object) -> str:
        if isinstance(item, str):
            return json.dumps(item, ensure_ascii=False)
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, (int, float)):
            return repr(item)
        if isinstance(item, (list, tuple)):
            return "[" + ", ".join(value(entry) for entry in item) + "]"
        raise ValueError(f"unsupported settings value: {item!r}")

    lines = [f"{key} = {value(item)}" for key, item in data.items()
             if not isinstance(item, dict)]
    for key, item in data.items():
        if isinstance(item, dict):
            name = f"{prefix}.{key}" if prefix else str(key)
            lines += ["", f"[{name}]", _toml_dump(item, name).rstrip()]
    return "\n".join(lines) + "\n"


def _write_config(config_path: Path, updates: dict) -> None:
    merged = dict(_read_config(config_path))
    for key, value in updates.items():
        current = merged.get(key)
        merged[key] = ({**current, **value}
                       if isinstance(value, dict) and isinstance(current, dict)
                       else value)
    text = _toml_dump(merged).lstrip("\n")
    tomllib.loads(text)  # a text that cannot be read back is never written
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = config_path.with_name(config_path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, config_path)


def get_settings(handler) -> None:
    _require_local(handler)
    handler._send_json(
        200, build_settings_payload(_resolve_config_path(handler.viewer)))


def dispatch_post(handler, path: str) -> None:
    if path == SETTINGS_PATH:
        return post_settings(handler)
    if path == PROBE_PATH:
        return post_probe(handler)
    raise ApiError(404, "unknown endpoint")


def post_settings(handler) -> None:
    _require_local(handler)
    payload = _read_json_object(handler)
    _reject_secret_fields(payload)
    fields = {}
    for key, kind in FIELD_SPECS:
        value = payload.get(key)
        if value is None:
            continue
        if not VALIDATORS[kind](value):
            raise ApiError(400, f"the {key} is not a valid {kind} value")
        fields[key] = value.strip() if kind == "text" else value
    env = fields.get("api_key_env")
    if env is not None and not ENV_NAME_RE.fullmatch(env):
        raise ApiError(400, ENV_NAME_MESSAGE)
    effort = fields.get("reasoning_effort") or ""
    if effort and any(character.isspace() for character in effort):
        raise ApiError(400, "the reasoning_effort must be one word")
    if fields.get("request_timeout_s", 1) <= 0:
        raise ApiError(400, "the request_timeout_s must be greater than 0")
    if "base_url" in payload:
        fields["base_url"] = _validate_base_url(
            str(payload.get("base_url") or ""))
    critic = {k[7:]: v for k, v in fields.items() if k.startswith("critic_")}
    agent = {k: v for k, v in fields.items() if not k.startswith("critic_")}
    agent.update({"critic": critic} if critic else {})
    config_path = _resolve_config_path(handler.viewer)
    _write_config(config_path, {"agent": agent})
    handler._send_json(200, build_settings_payload(config_path))


def post_probe(handler) -> None:
    _require_local(handler)
    payload = _read_json_object(handler, optional=True)
    _reject_secret_fields(payload)
    section = _read_config(_resolve_config_path(handler.viewer)).get("agent")
    agent = section if isinstance(section, dict) else {}
    base_url = _validate_base_url(
        payload.get("base_url") or agent.get("base_url") or "", required=True)
    model = str(payload.get("model") or agent.get("model") or "").strip()
    env = str(payload.get("api_key_env") or agent.get(
        "api_key_env") or DEFAULT_API_KEY_ENV).strip()
    if not ENV_NAME_RE.fullmatch(env):
        raise ApiError(400, ENV_NAME_MESSAGE)
    secret = os.environ.get(env, "").strip()
    started = time.perf_counter()

    def outcome(ok, status, error, model_found=None, models_count=None):
        return {"ok": ok, "status_code": status,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "model_found": model_found, "models_count": models_count,
                "error": error}

    try:
        request = Request(base_url.rstrip("/") + "/models",
                          headers={"Accept": "application/json"})
        if secret:
            request.add_header("Authorization", "Bearer " + secret)
        opener = build_opener(ProxyHandler(
            {} if _is_local_url(base_url) else None))
        with opener.open(request, timeout=PROBE_TIMEOUT_S) as response:
            status_code = int(response.status)
            raw = response.read(1024 * 1024).decode("utf-8", "replace")
        answer = outcome(True, status_code, "")
        if status_code == 200:
            try:
                entries = json.loads(raw).get("data")
            except (ValueError, AttributeError):
                entries = None
            if isinstance(entries, list):
                answer["models_count"] = len(entries)
                answer["model_found"] = bool(model) and any(
                    isinstance(i, dict) and i.get("id") == model for i in entries)
    except HTTPError as exc:
        try:
            body = exc.read(4096).decode("utf-8", "replace").strip()[:512]
        except (OSError, ValueError):
            body = ""
        message = f"HTTP Error {exc.code}: {exc.reason} {body}".strip()
        answer = outcome(False, int(exc.code), _redact(message, secret))
    except Exception as exc:  # URLError, timeout or anything else: never a 500
        reason = getattr(exc, "reason", None) or exc
        answer = outcome(False, None, _redact(str(reason), secret))
    answer.update({"base_url": base_url, "model": model, "api_key_env": env,
                   "api_key_present": bool(secret), "is_local_endpoint": _is_local_url(base_url)})
    handler._send_json(200, answer)

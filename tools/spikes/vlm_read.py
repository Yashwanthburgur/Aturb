"""Spike C: read an image with a multimodal chat model.

Reads the local ``aturb.local.toml`` for the ``[agent]`` provider settings
(``base_url``, ``model``, ``api_key_env``). The API key is read from the
shell environment first and falls back to the ``.env`` file. The image is
base64-encoded and sent as an OpenAI-compatible ``image_url`` data URI in a
single non-streaming Chat Completions request.

Usage:
    uv run python tools/spikes/vlm_read.py --image <path> --prompt-file <path> [--model <name>]

Exit codes: 0 the call succeeded, 1 the call failed, 2 the configuration is
incomplete (no API key), in which case no request is sent.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
ENV_FILE = REPO_ROOT / ".env"

TIMEOUT_S = 180  # starting default
MAX_TOKENS = 4096  # starting default
ENDPOINT_PATH = "/chat/completions"
REDACTED = "<redacted>"
MEDIA_TYPES = {".png": "image/png",
               ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def load_local_config(path: Path) -> dict[str, Any]:
    """Read the [agent] table of aturb.local.toml."""
    if not path.is_file():
        return {}
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    agent = data.get("agent", {})
    return agent if isinstance(agent, dict) else {}


def load_env_file(path: Path) -> dict[str, str]:
    """Read the KEY=VALUE pairs of a .env file. The values are never printed."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name:
            values[name] = value
    return values


def resolve_api_key(api_key_env: str) -> str:
    """Return the key from the environment, falling back to the .env file."""
    value = os.environ.get(api_key_env, "").strip()
    if value:
        return value
    return load_env_file(ENV_FILE).get(api_key_env, "").strip()


def redact(text: str, secret: str) -> str:
    """Replace every occurrence of the API key with a placeholder."""
    if not secret:
        return text
    return text.replace(secret, REDACTED)


def media_type_for(path: Path) -> str:
    media_type = MEDIA_TYPES.get(path.suffix.lower())
    if media_type is None:
        raise ValueError(f"unsupported image extension: {path.suffix!r}")
    return media_type


def build_request_body(model: str, prompt: str, image_path: Path,
                       max_tokens: int = MAX_TOKENS) -> dict[str, Any]:
    media_type = media_type_for(image_path)
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{media_type};base64,{encoded}"},
                    },
                ],
            }
        ],
        "max_tokens": max_tokens,
        "stream": False,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--prompt-file", required=True, type=Path)
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    args = parser.parse_args(argv[1:])
    if args.max_tokens <= 0:
        print("error: --max-tokens must be greater than 0", file=sys.stderr)
        return 2

    if not args.image.is_file():
        print(f"error: no image at {args.image}", file=sys.stderr)
        return 2
    if not args.prompt_file.is_file():
        print(f"error: no prompt file at {args.prompt_file}", file=sys.stderr)
        return 2
    try:
        media_type_for(args.image)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    agent = load_local_config(LOCAL_CONFIG)
    base_url = str(agent.get("base_url", "")).rstrip("/")
    model = args.model or str(agent.get("model", ""))
    api_key_env = str(agent.get("api_key_env", "NVIDIA_API_KEY"))
    if not base_url or not model:
        print("error: aturb.local.toml [agent] must set base_url and model",
              file=sys.stderr)
        return 2
    api_key = resolve_api_key(api_key_env)
    if not api_key:
        print(f"error: no API key in ${api_key_env} or in {ENV_FILE.name}",
              file=sys.stderr)
        return 2

    prompt = args.prompt_file.read_text(encoding="utf-8").strip()
    body = build_request_body(model, prompt, args.image, args.max_tokens)
    url = base_url + ENDPOINT_PATH
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(
            f"error: HTTP {exc.code}: {redact(detail, api_key)}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"error: {redact(str(exc), api_key)}", file=sys.stderr)
        return 1

    choices = payload.get("choices") or []
    message = choices[0].get("message", {}) if choices else {}
    print(message.get("content", ""))
    usage = payload.get("usage") or {}
    print(
        "usage: "
        f"prompt_tokens={usage.get('prompt_tokens')} "
        f"completion_tokens={usage.get('completion_tokens')} "
        f"total_tokens={usage.get('total_tokens')}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

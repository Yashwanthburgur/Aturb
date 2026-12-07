"""Spike: one vision call through the production vision client.

Loads ``aturb.local.toml`` (with a ``.env`` fallback for the API key, like
the other spikes), builds the vision client via ``vision_client_from_config``,
renders the stub fixture to a temporary PNG, prepares it with
``prepare_image`` and sends one ``ModelRequest``. Prints the reply text and
the token counts. Never prints the API key or the base64 payload.

Usage:
    uv run python tools/spikes/vision_smoke.py

Exit codes: 0 the call succeeded, 1 the call failed, 2 the configuration is
incomplete (no API key), in which case no request is sent.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
ENV_FILE = REPO_ROOT / ".env"
FIXTURE = REPO_ROOT / "packs" / "stub" / "fixtures" / "plate_2holes.step"
PROMPT = "Describe the shape in one sentence."
MAX_OUTPUT_TOKENS = 1024  # starting default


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


def main() -> int:
    from aturb.agent.config import vision_settings
    from aturb.agent.images import prepare_image
    from aturb.agent.model import vision_client_from_config
    from aturb.agent.types import ModelRequest
    from aturb.config import load_config
    from aturb.verify.render import render_view

    cfg = load_config(LOCAL_CONFIG)
    for name, value in load_env_file(ENV_FILE).items():
        os.environ.setdefault(name, value)
    try:
        client = vision_client_from_config(cfg)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    settings = vision_settings(cfg)
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "plate_2holes.png"
        render_view(FIXTURE, "iso", png)
        image = prepare_image(png, label="plate_2holes")
        request = ModelRequest(
            prompt=PROMPT,
            model=str(settings["model"]),
            max_output_tokens=MAX_OUTPUT_TOKENS,
            images=(image,),
        )
        try:
            response = client.complete(request)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    print(response.text)
    print(f"usage: input_tokens={response.input_tokens} "
          f"output_tokens={response.output_tokens}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

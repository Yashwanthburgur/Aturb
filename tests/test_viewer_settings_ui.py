"""Offline tests for the first-run BYOK setup wizard UI (P28-02).

Every test talks to a real loopback server serving the bundled static assets.
No test leaves the machine, needs FreeCAD or calls a provider, and no test
touches a real config file.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import urllib.error
import urllib.request
from pathlib import Path

from clients.viewer.server import create_server, serve_in_thread
from clients.viewer.workspace import load_workspace

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC = REPO_ROOT / "clients" / "viewer" / "static"


def _write_workspace(root: Path) -> Path:
    """Write a minimal populated workspace and return its folder."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n',
        encoding="utf-8",
    )
    return root


@contextlib.contextmanager
def _serving(tmp_path: Path):
    """Serve one workspace over loopback with an isolated config path."""
    config_path = tmp_path / "aturb.local.toml"
    workspace = load_workspace(_write_workspace(tmp_path / "open"))
    server = create_server(workspace, port=0, config_path=config_path)
    thread = serve_in_thread(server)
    try:
        yield server, config_path
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(server, path: str) -> tuple[int, dict[str, str], bytes]:
    """Answer one GET request against the live server."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=30
    )
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def _request(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict, str]:
    """Answer one JSON request against the live server."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json",
               "Accept": "application/json"}
    request = urllib.request.Request(
        url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read().decode("utf-8")
            return response.status, json.loads(raw), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        return exc.code, body, raw


def test_the_page_serves_the_settings_wizard(tmp_path):
    """GET / answers 200 with the wizard markup and no password inputs."""
    with _serving(tmp_path) as (server, _):
        status, _, body = _get(server, "/")
    assert status == 200
    html = body.decode("utf-8")
    for marker in (
        'id="settings-toggle"',
        'id="settings-panel"',
        'id="settings-base-url"',
        'id="settings-model"',
        'id="settings-api-key-env"',
        'id="settings-probe"',
        'id="settings-save"',
        '<script src="/settings.js"></script>',
    ):
        assert marker in html, marker
    assert 'type="password"' not in html


def test_settings_js_is_served_and_safe(tmp_path):
    """GET /settings.js answers 200 with JavaScript and no raw-secret keys."""
    with _serving(tmp_path) as (server, _):
        status, headers, body = _get(server, "/settings.js")
    assert status == 200
    assert headers["Content-Type"] == "application/javascript; charset=utf-8"
    text = body.decode("utf-8")
    assert "/api/settings" in text
    assert "/api/settings/probe" in text
    assert "innerHTML" not in text
    assert '"api_key":' not in text
    assert '"apikey":' not in text
    assert '"secret":' not in text
    assert '"token":' not in text
    assert '"password":' not in text


def test_settings_end_to_end_on_the_same_server(tmp_path):
    """GET /api/settings needs setup, then POST updates it to configured."""
    with _serving(tmp_path) as (server, config_path):
        url = f"http://127.0.0.1:{server.bound_port}/api/settings"
        status, body, _ = _request(url)
        assert status == 200
        assert body["needs_setup"] is True
        assert body["configured"] is False
        status, body, _ = _request(url, "POST", {
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen2.5-coder:32b",
            "api_key_env": "ATURB_AGENT_API_KEY",
        })
        assert status == 200
        assert body["needs_setup"] is False
        assert body["configured"] is True
        status, body, _ = _request(url)
        assert status == 200
        assert body["needs_setup"] is False
        assert body["configured"] is True
        assert config_path.is_file()

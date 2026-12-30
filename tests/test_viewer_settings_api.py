"""Offline tests for the safe BYOK settings and probe endpoints (P28-01).

Every test runs against a real loopback viewer server and a tiny fake
OpenAI-compatible /models endpoint. No test leaves the machine, needs
FreeCAD or calls a real provider, and no test touches a real config file.
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import tomllib
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from clients.viewer.server import create_server, serve_in_thread
from clients.viewer.workspace import load_workspace

SENTINEL = "sk-sentinel-abc123"


class _FakeModelsHandler(BaseHTTPRequestHandler):
    """GET /models answers one model list, or a 401 that echoes the key."""

    unauthorized = False
    seen_auth: list[str | None] = []

    def log_message(self, fmt: str, *args) -> None:
        pass

    def do_GET(self) -> None:
        _FakeModelsHandler.seen_auth.append(self.headers.get("Authorization"))
        if not self.path.rstrip("/").endswith("/models"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.unauthorized:
            body = json.dumps({"error": "bad key: "
                               + (self.headers.get("Authorization") or "")})
            self.send_response(401)
        else:
            body = json.dumps({"data": [{"id": "demo-model"}]})
            self.send_response(200)
        body = body.encode("utf-8")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextlib.contextmanager
def _models_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeModelsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _write_workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n',
        encoding="utf-8")
    return root


@contextlib.contextmanager
def _serving(tmp_path: Path):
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


def _request(url: str, method: str = "GET", payload: dict | None = None,
             origin: str | None = None) -> tuple[int, dict, str]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json",
               "Accept": "application/json"}
    if origin is not None:
        headers["Origin"] = origin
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


def test_get_settings_on_a_missing_config_needs_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SENTINEL)
    with _serving(tmp_path) as (server, config_path):
        status, body, raw = _request(
            f"http://127.0.0.1:{server.bound_port}/api/settings")
    assert status == 200
    assert body["needs_setup"] is True
    assert body["configured"] is False
    assert body["api_key_env"] == "ATURB_AGENT_API_KEY"
    assert body["api_key_present"] is True
    assert body["missing_fields"] == ["base_url", "model"]
    assert SENTINEL not in raw
    assert not config_path.exists()


def test_post_settings_saves_and_preserves_unrelated_sections(
        tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_TEST_KEY", SENTINEL)
    with _models_server() as models:
        base_url = f"http://127.0.0.1:{models.server_address[1]}/v1"
        with _serving(tmp_path) as (server, config_path):
            config_path.write_text('[cad]\ncmd = "C:\\\\fake\\\\cad.exe"\n',
                                   encoding="utf-8")
            url = f"http://127.0.0.1:{server.bound_port}/api/settings"
            status, body, _ = _request(url, "POST", {
                "base_url": base_url, "model": "demo-model",
                "api_key_env": "ATURB_TEST_KEY", "stream": False,
                "critic_auto_repair": True})
            assert status == 200
            assert body["configured"] is True and body["needs_setup"] is False
            assert body["api_key_present"] is True
            assert body["stream"] is False
            assert body["critic_auto_repair"] is True
            text = config_path.read_text(encoding="utf-8")
            parsed = tomllib.loads(text)
            assert parsed["cad"]["cmd"] == "C:\\fake\\cad.exe"
            assert parsed["agent"]["api_key_env"] == "ATURB_TEST_KEY"
            assert parsed["agent"]["stream"] is False
            assert SENTINEL not in text
            status, body, raw = _request(url)
            assert status == 200
            assert body["api_key_present"] is True
            assert body["configured"] is True
            assert SENTINEL not in raw


def test_settings_security_rejections(tmp_path):
    with _serving(tmp_path) as (server, _):
        url = f"http://127.0.0.1:{server.bound_port}/api/settings"
        for payload in ({"api_key": "sk-x"}, {"secret": "x"}, {"token": "x"}):
            status, body, _ = _request(url, "POST", payload)
            assert status == 400, payload
            assert "api_key_env" in body["error"]
        for bad in ("bad-name", "123"):
            status, _, _ = _request(url, "POST", {"api_key_env": bad})
            assert status == 400, bad
        status, _, _ = _request(
            url, "POST", {"base_url": "file:///etc/passwd"})
        assert status == 400
        status, _, _ = _request(
            f"http://127.0.0.1:{server.bound_port}/api/settings",
            origin="https://evil.example")
        assert status == 403


def test_probe_against_a_local_models_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_TEST_KEY", SENTINEL)
    with _models_server() as models:
        base_url = f"http://127.0.0.1:{models.server_address[1]}/v1"
        with _serving(tmp_path) as (server, _):
            url = f"http://127.0.0.1:{server.bound_port}/api/settings/probe"
            status, body, raw = _request(url, "POST", {
                "base_url": base_url, "model": "demo-model",
                "api_key_env": "ATURB_TEST_KEY"})
            assert status == 200
            assert body["ok"] is True
            assert body["status_code"] == 200
            assert body["model_found"] is True
            assert body["models_count"] == 1
            assert body["is_local_endpoint"] is True
            assert body["api_key_present"] is True
            assert _FakeModelsHandler.seen_auth[-1] == f"Bearer {SENTINEL}"
            assert SENTINEL not in raw
            _FakeModelsHandler.unauthorized = True
            try:
                status, body, raw = _request(url, "POST", {
                    "base_url": base_url, "model": "demo-model",
                    "api_key_env": "ATURB_TEST_KEY"})
            finally:
                _FakeModelsHandler.unauthorized = False
            assert status == 200
            assert body["ok"] is False
            assert body["status_code"] == 401
            assert "<redacted>" in body["error"]
            assert SENTINEL not in raw


def test_probe_of_an_unreachable_endpoint_answers_200(tmp_path):
    with _serving(tmp_path) as (server, _):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        dead_port = probe.getsockname()[1]
        probe.close()
        url = f"http://127.0.0.1:{server.bound_port}/api/settings/probe"
        status, body, _ = _request(url, "POST", {
            "base_url": f"http://127.0.0.1:{dead_port}/v1", "model": "m"})
        assert status == 200
        assert body["ok"] is False
        assert body["status_code"] is None
        assert body["error"]

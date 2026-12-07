"""Tests for the FreeCAD panel HTTP client against a fake loopback server."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from clients.freecad_panel.api_client import AturbApiError, AturbClient


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_png(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.last_request = (
            "GET", self.path, None, self.headers.get("Host"))
        if self.path == "/api/manifest":
            self._send_json(200, {"status": "ok", "part_id": "part0001"})
        elif self.path == "/api/history":
            self._send_json(200, {"has_history": True,
                            "active_revision": "r0001"})
        elif self.path.startswith("/api/files/"):
            kind = self.path[len("/api/files/"):]
            body = b"binary-" + kind.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/api/pending/files/"):
            kind = self.path[len("/api/pending/files/"):]
            if kind == "native_file":
                body = b"pending-native"
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._send_json(404, {"error": "no pending revision"})
        elif self.path.startswith("/api/pending/renders/"):
            view = self.path[len("/api/pending/renders/"):]
            if view == "sheet":
                self._send_png(b"png-pending-sheet")
            else:
                self._send_json(404, {"error": "unknown render view"})
        elif self.path.startswith("/api/renders/"):
            view = self.path[len("/api/renders/"):]
            if view == "sheet":
                self._send_png(b"png-active-sheet")
            else:
                self._send_json(404, {"error": "unknown render view"})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        payload = json.loads(body) if body else {}
        self.server.last_request = (
            "POST", self.path, payload, self.headers.get("Host"))
        if self.path == "/api/edit":
            if payload.get("instruction") == "busy":
                self._send_json(
                    409, {"error": "another edit is already running"})
            elif payload.get("instruction") == "refused":
                self._send_json(422, {"error": "the edit was refused"})
            else:
                self._send_json(
                    200, {"status": "pending", "revision_id": "r0002"})
        elif self.path == "/api/approve":
            self._send_json(200, {"status": "approved",
                            "revision_id": payload.get("revision_id")})
        elif self.path == "/api/reject":
            self._send_json(200, {"status": "rejected",
                            "revision_id": payload.get("revision_id")})
        elif self.path == "/api/rollback":
            self._send_json(
                200, {"status": "ok", "active_revision": payload.get("revision_id")})
        elif self.path == "/api/generate":
            self._send_json(200, {"status": "ok", "part_id": "part0001"})
        else:
            self._send_json(404, {"error": "not found"})


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.last_request = None
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_host_header_and_endpoints(server, tmp_path):
    port = server.server_address[1]
    client = AturbClient(port)
    manifest = client.get_manifest()
    assert manifest["status"] == "ok"
    assert server.last_request[3] == f"127.0.0.1:{port}"
    history = client.get_history()
    assert history["active_revision"] == "r0001"
    dest = tmp_path / "out.step"
    client.download("step_file", dest)
    assert dest.read_bytes() == b"binary-step_file"
    result = client.edit("make it bigger")
    assert result["status"] == "pending"
    assert server.last_request[2] == {"instruction": "make it bigger"}
    result = client.approve("r0002")
    assert result["status"] == "approved"
    assert server.last_request[2] == {"revision_id": "r0002"}
    result = client.reject("r0002")
    assert result["status"] == "rejected"
    assert server.last_request[2] == {"revision_id": "r0002"}
    result = client.rollback("r0001")
    assert result["active_revision"] == "r0001"
    assert server.last_request[2] == {"revision_id": "r0001"}
    result = client.generate("build a plate")
    assert result["status"] == "ok"
    assert server.last_request[2] == {"requirement": "build a plate"}


def test_busy_and_refused_raise_aturb_api_error(server):
    port = server.server_address[1]
    client = AturbClient(port)
    with pytest.raises(AturbApiError) as exc:
        client.edit("busy")
    assert exc.value.status == 409
    assert exc.value.message == "another edit is already running"
    with pytest.raises(AturbApiError) as exc:
        client.edit("refused")
    assert exc.value.status == 422
    assert exc.value.message == "the edit was refused"


def test_closed_port_raises_aturb_api_error():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    client = AturbClient(port)
    with pytest.raises(AturbApiError) as exc:
        client.get_manifest()
    assert exc.value.status == 0
    assert f"not running on port {port}" in exc.value.message


def test_download_pending_round_trip_and_404(server, tmp_path):
    port = server.server_address[1]
    client = AturbClient(port)
    dest = tmp_path / "cand.FCStd"
    client.download_pending("native_file", dest)
    assert dest.read_bytes() == b"pending-native"
    with pytest.raises(AturbApiError) as exc:
        client.download_pending("step_file", tmp_path / "cand.step")
    assert exc.value.status == 404


def test_download_render_round_trip(server, tmp_path):
    port = server.server_address[1]
    client = AturbClient(port)
    dest = tmp_path / "sheet.png"
    client.download_render("sheet", dest)
    assert dest.read_bytes() == b"png-active-sheet"
    assert server.last_request[1] == "/api/renders/sheet"
    pending_dest = tmp_path / "pending_sheet.png"
    client.download_render("sheet", pending_dest, pending=True)
    assert pending_dest.read_bytes() == b"png-pending-sheet"
    assert server.last_request[1] == "/api/pending/renders/sheet"


def test_download_render_404(server, tmp_path):
    port = server.server_address[1]
    client = AturbClient(port)
    with pytest.raises(AturbApiError) as exc:
        client.download_render("iso", tmp_path / "iso.png")
    assert exc.value.status == 404
    with pytest.raises(AturbApiError) as exc:
        client.download_render("iso", tmp_path / "iso.png", pending=True)
    assert exc.value.status == 404


def test_download_render_refuses_a_path(server, tmp_path):
    port = server.server_address[1]
    client = AturbClient(port)
    with pytest.raises(ValueError):
        client.download_render("../secret", tmp_path / "secret.png")
    with pytest.raises(ValueError):
        client.download_render("renders/sheet.png", tmp_path / "sheet.png")

"""Offline tests for empty-workspace boot and socket disconnect cleanup."""

from __future__ import annotations

import contextlib
import http.client
import json
import socket
import struct
import time
from pathlib import Path

import pytest

from clients.viewer.cli import start_viewer
from clients.viewer.server import ViewerServer, create_server, serve_in_thread
from clients.viewer.workspace import (
    DECLARED_ARTIFACT_KINDS,
    LoadedWorkspace,
    WorkspaceError,
    load_workspace,
)


def _write_workspace(root: Path) -> Path:
    """Write a minimal workspace with a manifest and return its folder."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n',
        encoding="utf-8")
    return root


@contextlib.contextmanager
def _serving(server: ViewerServer):
    """Serve one bound viewer until the test finishes."""
    thread = serve_in_thread(server)
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(server: ViewerServer, path: str) -> tuple[int, dict]:
    """Answer one GET request and return the status and the JSON body."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=10)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _post(server: ViewerServer, path: str, payload: dict) -> tuple[int, dict]:
    """Send one POST request and return the status and the JSON body."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=10)
    try:
        connection.request("POST", path, body=json.dumps(payload),
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _wait_for_status(server: ViewerServer, job_id: str, status: str) -> dict:
    """Poll one job until it reaches the status and return its snapshot."""
    deadline = time.monotonic() + 10.0
    snapshot: dict = {}
    while time.monotonic() < deadline:
        code, snapshot = _get(server, f"/api/jobs/{job_id}")
        assert code == 200
        if snapshot["status"] == status:
            return snapshot
        time.sleep(0.05)
    raise AssertionError(f"job did not reach {status}: {snapshot}")


def test_load_workspace_refuses_an_empty_folder_by_default(tmp_path: Path):
    """Without allow_empty a folder without a manifest is refused."""
    root = tmp_path / "empty"
    root.mkdir()
    with pytest.raises(WorkspaceError):
        load_workspace(root)


def test_load_workspace_allows_an_empty_folder_when_asked(tmp_path: Path):
    """With allow_empty an existing folder loads as an empty workspace."""
    root = tmp_path / "empty"
    root.mkdir()
    workspace = load_workspace(root, allow_empty=True)
    assert isinstance(workspace, LoadedWorkspace)
    assert workspace.empty is True
    assert workspace.manifest == {"status": "empty", "empty": True}
    assert workspace.artifacts == {
        kind: None for kind in DECLARED_ARTIFACT_KINDS}
    assert workspace.history_root == root.resolve()
    assert workspace.active_revision is None


def test_allow_empty_still_refuses_missing_and_unusable_folders(
        tmp_path: Path):
    """allow_empty never hides a missing, malformed or non-directory path."""
    with pytest.raises(WorkspaceError):
        load_workspace(tmp_path / "nowhere", allow_empty=True)
    not_a_dir = tmp_path / "plain"
    not_a_dir.write_text("not a folder", encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(not_a_dir, allow_empty=True)
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "result.toml").write_text('status = "unclosed\n',
                                        encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(broken, allow_empty=True)


def test_an_empty_directory_boots_and_serves_the_viewer(tmp_path: Path):
    """start_viewer boots on an empty folder and every read endpoint answers."""
    empty = tmp_path / "empty"
    empty.mkdir()
    with _serving(start_viewer(empty, port=0)) as server:
        assert server.workspace.empty is True
        status, manifest = _get(server, "/api/manifest")
        assert status == 200
        assert manifest["empty"] is True
        assert manifest["engineering"] is None
        assert manifest["assembly"] is None
        status, history = _get(server, "/api/history")
        assert status == 200
        assert history["revisions"] == []
        status, _ = _get(server, "/api/mesh")
        assert status == 404
        status, jobs = _get(server, "/api/jobs")
        assert status == 200
        assert jobs["active"] is None
        assert jobs["jobs"] == []


def test_a_generate_job_swaps_an_empty_workspace(tmp_path: Path):
    """A finished generate job replaces the empty workspace of the viewer."""
    empty = tmp_path / "empty"
    empty.mkdir()
    fresh = load_workspace(_write_workspace(tmp_path / "fresh"))

    def generate_handler(requirement: str):
        return fresh, {"workspace": "fresh", "status": "ok"}

    with _serving(start_viewer(empty, port=0,
                               generate_handler=generate_handler)) as server:
        status, body = _post(server, "/api/jobs/start",
                             {"kind": "generate", "requirement": "A plate"})
        assert status == 202
        snapshot = _wait_for_status(server, body["job_id"], "succeeded")
        assert snapshot["result"] == {"workspace": "fresh", "status": "ok"}
        assert server.workspace.root == fresh.root
        status, manifest = _get(server, "/api/manifest")
        assert status == 200
        assert manifest["empty"] is False


def _abort_connection(port: int, *, send_request: bool) -> None:
    """Open one socket, optionally send a GET, and abort it with a reset."""
    with socket.socket() as probe:
        probe.connect(("127.0.0.1", port))
        if send_request:
            probe.sendall(b"GET /api/manifest HTTP/1.1\r\n"
                          b"Host: 127.0.0.1\r\n\r\n")
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                         struct.pack("ii", 1, 0))


def test_disconnects_do_not_crash_the_server(tmp_path: Path):
    """Aborted sockets and raised disconnect errors never take the server down."""
    workspace = _write_workspace(tmp_path / "open")
    with _serving(create_server(load_workspace(workspace), port=0)) as server:
        for send_request in (False, True, True):
            _abort_connection(server.bound_port, send_request=send_request)
        for error in (BrokenPipeError("gone"), ConnectionResetError("gone"),
                      ConnectionAbortedError("gone")):
            try:
                raise error
            except Exception:
                server.handle_error(None, ("127.0.0.1", 0))
        status, manifest = _get(server, "/api/manifest")
        assert status == 200
        assert manifest["status"] == "ok"
        assert manifest["empty"] is False

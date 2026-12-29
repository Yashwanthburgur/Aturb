"""Offline tests for the background job endpoints of the viewer (P25-03B).

Every test runs against a real loopback server with fast fake handlers. No
test leaves the machine, needs FreeCAD or calls a provider.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from aturb.agent.cancel import check_cancelled
from clients.viewer.server import create_server, serve_in_thread
from clients.viewer.workspace import load_workspace


def _write_workspace(root: Path) -> Path:
    """Write a minimal workspace with a manifest and return its folder."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n',
        encoding="utf-8")
    return root


@contextlib.contextmanager
def _serving(tmp_path: Path, **handlers):
    """Serve a minimal workspace over loopback and stop the server after."""
    server = create_server(load_workspace(_write_workspace(tmp_path / "open")),
                           port=0, **handlers)
    thread = serve_in_thread(server)
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _request(server, method: str, path: str, payload: dict | None = None,
             origin: str | None = None) -> tuple[int, dict]:
    """Send one request and return the status and the JSON answer."""
    url = f"http://127.0.0.1:{server.bound_port}{path}"
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if origin is not None:
        headers["Origin"] = origin
    request = urllib.request.Request(
        url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _wait_for_status(server, job_id: str, status: str,
                     timeout: float = 10.0) -> dict:
    """Poll one job until it reaches the status and return its snapshot."""
    deadline = time.monotonic() + timeout
    snapshot: dict = {}
    while time.monotonic() < deadline:
        code, snapshot = _request(server, "GET", f"/api/jobs/{job_id}")
        assert code == 200
        if snapshot["status"] == status:
            return snapshot
        time.sleep(0.05)
    raise AssertionError(f"job did not reach {status}: {snapshot}")


def test_start_generate_job_runs_swaps_workspace_and_lists(tmp_path):
    """A started generate job succeeds, swaps the workspace and is listed."""
    fresh = load_workspace(_write_workspace(tmp_path / "fresh"))

    def generate_handler(requirement: str):
        assert requirement == "A plate 120 mm by 60 mm"
        return fresh, {"workspace": "fresh", "status": "ok",
                       "stop_reason": "built"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        before = server.workspace.root
        status, body = _request(server, "POST", "/api/jobs/start",
                                {"kind": "generate",
                                 "requirement": "A plate 120 mm by 60 mm"})
        assert status == 202
        assert body["status"] in {"queued", "running"}
        job_id = body["job_id"]
        snapshot = _wait_for_status(server, job_id, "succeeded")
        assert snapshot["result"] == {"workspace": "fresh", "status": "ok",
                                      "stop_reason": "built"}
        assert server.workspace.root == fresh.root
        assert server.workspace.root != before
        status, listing = _request(server, "GET", "/api/jobs")
        assert status == 200
        assert listing["active"] is None
        assert [job["job_id"] for job in listing["jobs"]] == [job_id]


def test_second_job_while_one_is_running_is_refused_with_409(tmp_path):
    """A second start while the slot is busy answers 409 and names the job."""
    gate = threading.Event()
    entered = threading.Event()

    def generate_handler(requirement: str):
        entered.set()
        gate.wait(10.0)
        return None, {"status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        status, body = _request(server, "POST", "/api/jobs/start",
                                {"kind": "generate", "requirement": "First"})
        assert status == 202
        first = body["job_id"]
        assert entered.wait(5.0)
        status, body = _request(server, "POST", "/api/jobs/start",
                                {"kind": "generate", "requirement": "Second"})
        assert status == 409
        assert body["active_job_id"] == first
        assert "error" in body
        gate.set()
        _wait_for_status(server, first, "succeeded")


def test_cancel_stops_a_running_job_without_swapping_the_workspace(tmp_path):
    """A cancel stops a cooperative job and the workspace stays as it was."""
    entered = threading.Event()
    fresh = load_workspace(_write_workspace(tmp_path / "fresh"))

    def generate_handler(requirement: str):
        entered.set()
        for _ in range(500):
            check_cancelled()
            time.sleep(0.01)
        return fresh, {"status": "ok"}

    with _serving(tmp_path, generate_handler=generate_handler) as server:
        before = server.workspace.root
        status, body = _request(server, "POST", "/api/jobs/start",
                                {"kind": "generate", "requirement": "A plate"})
        assert status == 202
        job_id = body["job_id"]
        assert entered.wait(5.0)
        status, body = _request(server, "POST", f"/api/jobs/{job_id}/cancel",
                                {"reason": "user pressed stop"})
        assert status == 200
        assert body["cancel_requested"] is True
        snapshot = _wait_for_status(server, job_id, "cancelled")
        assert "user pressed stop" in snapshot["error"]
        assert server.workspace.root == before


def test_validation_and_error_answers_of_the_job_endpoints(tmp_path):
    """Bad kinds, missing handlers, unknown ids and foreign origins refuse."""
    with _serving(tmp_path) as server:
        status, body = _request(server, "POST", "/api/jobs/start",
                                {"kind": "bogus"})
        assert status == 400
        status, body = _request(server, "POST", "/api/jobs/start",
                                {"kind": "generate", "requirement": "A plate"})
        assert status == 503
        status, body = _request(server, "GET", "/api/jobs/job_missing")
        assert status == 404
        status, body = _request(server, "POST", "/api/jobs/job_missing/cancel",
                                {})
        assert status == 404
        status, body = _request(server, "GET", "/api/jobs",
                                origin="https://evil.example")
        assert status == 403
        status, body = _request(server, "GET", "/api/jobs/job_x?after=-1")
        assert status == 400
        status, body = _request(
            server, "GET", "/api/jobs/job_x?include_prompts=2")
        assert status == 400

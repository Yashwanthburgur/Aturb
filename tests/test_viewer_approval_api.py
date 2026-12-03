"""Offline tests for the approval and the rejection endpoints of the viewer.

Every test runs against a real loopback server with a fake model client and
the stub pack. No test leaves the machine and no test calls a provider.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import threading
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from clients.viewer.edit_api import EditService
from clients.viewer.generate_api import MAX_BODY_BYTES
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKS_ROOT = REPO_ROOT / "packs"
STUB_PACK = load_manifest(PACKS_ROOT / "stub" / "pack.toml")
SECRET = "TEST_APPROVAL_SECRET_999"
GOOD = ("# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 120.0\n"
        "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
EDITED = ("# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 130.0\n"
          "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
INSTRUCTION = "Make the plate 10 mm longer"
PATHS = ["/api/approve", "/api/reject"]


class _FakeClient:
    """A model client that answers from canned text."""

    def __init__(self, text: str = GOOD):
        self.text = text
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        """Answer with the canned text and count the call."""
        self.requests.append(request)
        return ModelResponse(text=self.text, input_tokens=100, output_tokens=50)


def _service(client: _FakeClient | None = None, *,
             lock: threading.Lock | None = None) -> EditService:
    """Return an edit service that never leaves the machine."""
    config = {"active_pack": "stub", "timeouts": {"build_s": 60},
              "agent": {"model": "fake-model", "api_key_env": "ATURB_AGENT_API_KEY",
                        "max_attempts": 3}}
    return EditService(
        config_loader=lambda: config, packs_root=PACKS_ROOT,
        client_factory=lambda settings, api_key: client or _FakeClient(),
        lock=lock)


def _workspace(tmp_path: Path) -> Path:
    """Build a plain Phase 8 workspace with the stub pack."""
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(GOOD),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        agent_settings({"agent": {"model": "fake-model"}}), STUB_PACK,
        timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    return workspace


@contextlib.contextmanager
def _serving(workspace: Path, *, service: EditService | None = None):
    """Serve a workspace with the edit service and stop the server after."""
    editor = service.edit if service is not None else None
    roller = service.rollback if service is not None else None
    instance = ViewerServer(load_workspace(workspace), 0, edit_handler=editor,
                            rollback_handler=roller)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)


def _request(server: ViewerServer, method: str, path: str, *, host=None,
             origin=None, length=None, body: bytes = b"") -> tuple[int, bytes]:
    """Send one request and return the status and the answer."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=20)
    try:
        connection.putrequest(method, path, skip_host=True)
        for name, value in (("Host", host), ("Origin", origin)):
            if value is not None:
                connection.putheader(name, value)
        if method == "POST":
            connection.putheader("Content-Type", "application/json")
            connection.putheader(
                "Content-Length", length if length is not None else str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _json(server: ViewerServer, path: str, payload: dict) -> tuple[int, dict]:
    """Post one JSON body and return the status and the answer."""
    body = json.dumps(payload).encode("utf-8")
    status, raw = _request(server, "POST", path, body=body,
                           host=f"127.0.0.1:{server.bound_port}")
    return status, json.loads(raw)


def _answer(server: ViewerServer, path: str) -> dict:
    """Return the JSON body the server answers on a GET request."""
    code, raw = _request(server, "GET", path)
    assert code == 200
    return json.loads(raw)


@pytest.fixture
def served(tmp_path, monkeypatch):
    """Serve a workspace with an edit service and return the server."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SECRET)
    workspace = _workspace(tmp_path)
    client = _FakeClient(EDITED)
    with _serving(workspace, service=_service(client)) as server:
        yield server, workspace, client


def test_an_edit_waits_for_the_approval(served):
    """An edit answers pending and holds the report of the change."""
    server, _, _ = served
    status, answer = _json(server, "/api/edit", {"instruction": INSTRUCTION})
    assert status == 200
    assert answer["status"] == "pending"
    assert answer["promoted"] is False
    assert answer["revision_id"] == "r0002"
    assert answer["parent_revision"] == "r0001"
    assert answer["active_revision"] == "r0001"
    assert answer["change_report"] is not None
    assert answer["change_report"]["param_changes"]
    assert answer["report_text"]
    assert server.workspace.active_revision == "r0001"


def test_the_history_names_the_pending_revision(served):
    """The history of a pending revision holds the report of the change."""
    server, _, _ = served
    assert _json(server, "/api/edit", {"instruction": INSTRUCTION})[0] == 200
    history = _answer(server, "/api/history")
    assert history["active_revision"] == "r0001"
    assert history["pending_revision"] == "r0002"
    assert history["pending_change_report"] is not None
    assert history["pending_report_text"]
    assert history["revisions"][-1]["status"] == "pending"


def test_a_pending_revision_blocks_an_edit_and_a_rollback(served):
    """A pending revision refuses every other edit and every rollback."""
    server, _, client = served
    assert _json(server, "/api/edit", {"instruction": INSTRUCTION})[0] == 200
    calls = len(client.requests)
    status, answer = _json(server, "/api/edit", {"instruction": "Break it"})
    assert status == 422
    assert "error" in answer
    assert len(client.requests) == calls
    status, answer = _json(server, "/api/rollback", {"revision_id": "r0001"})
    assert status == 422
    assert "error" in answer
    history = _answer(server, "/api/history")
    assert [entry["id"]
            for entry in history["revisions"]] == ["r0001", "r0002"]


def test_an_approval_promotes_the_pending_revision(served):
    """An approval makes the pending revision the active one at once."""
    server, workspace, _ = served
    assert _json(server, "/api/edit", {"instruction": INSTRUCTION})[0] == 200
    status, answer = _json(server, "/api/approve", {"revision_id": "r0002"})
    assert status == 200
    assert answer["status"] == "approved"
    assert answer["revision_id"] == "r0002"
    assert answer["active_revision"] == "r0002"
    assert server.workspace.root == (
        workspace / "revisions" / "r0002").resolve()
    assert _answer(server, "/api/manifest")["status"] == "ok"
    code, raw = _request(server, "GET", "/api/files/part_file")
    assert code == 200
    assert b"130.0" in raw
    history = _answer(server, "/api/history")
    assert history["active_revision"] == "r0002"
    assert history["pending_revision"] is None
    assert history["pending_report_text"] == ""


def test_a_rejection_keeps_the_active_revision(served):
    """A rejection keeps the active revision and the folder of the revision."""
    server, workspace, _ = served
    assert _json(server, "/api/edit", {"instruction": INSTRUCTION})[0] == 200
    status, answer = _json(server, "/api/reject", {"revision_id": "r0002"})
    assert status == 200
    assert answer["status"] == "rejected"
    history = _answer(server, "/api/history")
    assert history["active_revision"] == "r0001"
    assert history["pending_revision"] is None
    assert history["pending_report_text"] == ""
    assert history["revisions"][-1]["status"] == "rejected"
    assert (workspace / "revisions" / "r0002").is_dir()
    status, answer = _json(server, "/api/edit", {"instruction": "Try again"})
    assert status == 200
    assert answer["status"] == "pending"
    assert answer["revision_id"] == "r0003"


@pytest.mark.parametrize("path", PATHS)
def test_a_revision_that_is_not_pending_is_refused(served, path):
    """A revision that does not wait for approval is refused with 422."""
    server, _, _ = served
    assert _json(server, "/api/edit", {"instruction": INSTRUCTION})[0] == 200
    assert _json(server, "/api/reject", {"revision_id": "r0002"})[0] == 200
    for revision in ("r0001", "r0002", "r9999"):
        status, answer = _json(server, path, {"revision_id": revision})
        assert status == 422
        assert "error" in answer


def test_a_foreign_or_malformed_request_is_refused(served, tmp_path):
    """A foreign address, a large body and a bad body are all refused."""
    server, _, _ = served
    port = server.bound_port
    for path in PATHS:
        for host, origin in ((f"evil.example:{port}", None),
                             (f"127.0.0.1:{port}", f"https://127.0.0.1:{port}")):
            status, payload = _request(server, "POST", path, host=host,
                                       origin=origin, body=b"{}")
            assert status == 403
            assert "error" in json.loads(payload)
        status, payload = _request(server, "POST", path, host=f"127.0.0.1:{port}",
                                   length=str(MAX_BODY_BYTES + 1))
        assert status == 413
        assert "error" in json.loads(payload)
        for body in (b"", b"not json", b"[]", b'{"revision_id": 7}',
                     b'{"revision_id": ""}', b'{"revision_id": "   "}', b"{}"):
            status, payload = _request(server, "POST", path,
                                       host=f"127.0.0.1:{port}", body=body)
            assert status == 400
            assert "error" in json.loads(payload)
    with _serving(_workspace(tmp_path)) as bare:
        for path in PATHS:
            status, payload = _request(bare, "POST", path, body=b"{}",
                                       host=f"127.0.0.1:{bare.bound_port}")
            assert status == 503
            assert "error" in json.loads(payload)


@pytest.mark.parametrize("path", PATHS)
def test_a_busy_service_refuses_a_second_decision(tmp_path, monkeypatch, path):
    """One decision runs at a time: a second request is refused with 409."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SECRET)
    workspace = _workspace(tmp_path)
    lock = threading.Lock()
    service = _service(_FakeClient(EDITED), lock=lock)
    with _serving(workspace, service=service) as server:
        assert _json(server, "/api/edit",
                     {"instruction": INSTRUCTION})[0] == 200
        body = json.dumps({"revision_id": "r0002"}).encode("utf-8")
        lock.acquire()
        try:
            status, payload = _request(server, "POST", path, body=body,
                                       host=f"127.0.0.1:{server.bound_port}")
        finally:
            lock.release()
    assert status == 409
    assert "error" in json.loads(payload)


def test_no_answer_names_a_path_of_the_host(served, tmp_path):
    """No answer of the viewer names a path of the host or the credential."""
    server, _, _ = served
    escaped = json.dumps(str(tmp_path))[1:-1]
    answers = []
    for path, payload in (("/api/edit", {"instruction": INSTRUCTION}),
                          ("/api/approve", {"revision_id": "r0002"}),
                          ("/api/reject", {"revision_id": "r0002"})):
        answers.append(json.dumps(_json(server, path, payload)[1]))
    answers.append(json.dumps(_answer(server, "/api/history")))
    for text in answers:
        assert escaped not in text
        assert SECRET not in text


def test_pending_files_returns_404_when_no_revision_is_pending(served):
    """The pending-files endpoint answers 404 when no revision waits."""
    server, _, _ = served
    status, body = _request(server, "GET", "/api/pending/files/native_file",
                            host=f"127.0.0.1:{server.bound_port}")
    assert status == 404
    assert b"no pending revision" in body


def test_pending_files_returns_candidate_bytes_when_pending(served):
    """The pending-files endpoint serves the candidate bytes when pending."""
    server, _, _ = served
    assert _json(server, "/api/edit", {"instruction": INSTRUCTION})[0] == 200
    for kind in ("native_file", "step_file"):
        status, body = _request(server, "GET", f"/api/pending/files/{kind}",
                                host=f"127.0.0.1:{server.bound_port}")
        assert status == 200
        assert len(body) > 0


def test_pending_files_rejects_unknown_kind(served):
    """The pending-files endpoint refuses an unknown artifact kind."""
    server, _, _ = served
    assert _json(server, "/api/edit", {"instruction": INSTRUCTION})[0] == 200
    status, body = _request(server, "GET", "/api/pending/files/bogus",
                            host=f"127.0.0.1:{server.bound_port}")
    assert status == 404

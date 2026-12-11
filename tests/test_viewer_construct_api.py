"""Offline tests for the incremental-construction endpoint of the viewer.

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
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from clients.viewer.construct_api import ConstructService
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKS_ROOT = REPO_ROOT / "packs"
STUB_PACK = load_manifest(PACKS_ROOT / "stub" / "pack.toml")
SECRET = "TEST_CONSTRUCT_SECRET_777"
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
BAD = "# STUB: fail=syntax_error\n"
PLAN_JSON = json.dumps({
    "summary": "base then details",
    "steps": [
        {"title": "base", "instruction": "build the base", "verify_focus": "solid"},
        {"title": "holes", "instruction": "add holes", "verify_focus": "holes"},
    ],
})


class _FakeClient:
    """A model client that answers from canned text."""

    def __init__(self, answers: str | list[str] = GOOD):
        self.answers = [answers] if isinstance(answers, str) else list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        """Answer with the canned text."""
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


def _config() -> dict:
    """Return the configuration of the offline tests."""
    return {"active_pack": "stub", "timeouts": {"build_s": 60},
            "agent": {"model": "fake-model", "api_key_env": "ATURB_AGENT_API_KEY",
                      "max_attempts": 1}}


def _service(client: _FakeClient | None = None,
             lock: threading.Lock | None = None) -> ConstructService:
    """Return a construct service that never leaves the machine."""
    return ConstructService(
        config_loader=_config, packs_root=PACKS_ROOT,
        client_factory=lambda settings, api_key: client or _FakeClient(),
        lock=lock)


def _workspace(tmp_path: Path) -> Path:
    """Build a plain workspace with the stub pack."""
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(GOOD),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        agent_settings({"agent": {"model": "fake-model"}}), STUB_PACK,
        timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    return workspace


def _seeded_workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    settings = agent_settings({"agent": {"model": "fake-model"}})
    runner = StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)
    result = generate_part("Build a plate", workspace, _FakeClient(GOOD), runner,
                           settings, STUB_PACK, timeout_s=60, part_id="old0001")
    write_generate_manifest(result)
    edit_part(workspace, "add holes", _FakeClient(
        GOOD), runner, settings, STUB_PACK, 60)
    return workspace


@contextlib.contextmanager
def _serving(workspace: Path, *, construct_handler=None):
    """Serve a workspace with the given handler and stop the server after."""
    instance = ViewerServer(load_workspace(workspace), 0,
                            construct_handler=construct_handler)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)


def _post(server: ViewerServer, *, host=None, origin=None, length=None,
          body: bytes = b"", path: str = "/api/construct",
          omit_length: bool = False) -> tuple[int, bytes]:
    """Send one POST request and return the status and the answer."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=20)
    try:
        connection.putrequest("POST", path, skip_host=True)
        for name, value in (("Host", host), ("Origin", origin)):
            if value is not None:
                connection.putheader(name, value)
        connection.putheader("Content-Type", "application/json")
        if not omit_length:
            connection.putheader(
                "Content-Length", length if length is not None else str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _get(server: ViewerServer, path: str) -> tuple[int, str, bytes]:
    """Answer one GET request and return the status, the type and the body."""
    host, port = server.server_address[:2]
    connection = http.client.HTTPConnection(str(host), int(port), timeout=20)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return (response.status, response.getheader("Content-Type") or "", response.read())
    finally:
        connection.close()


def _local_post(server: ViewerServer, payload: dict) -> tuple[int, dict]:
    """POST a JSON payload as a local request and return the decoded answer."""
    port = server.bound_port
    status, raw = _post(server, host=f"127.0.0.1:{port}",
                        origin=f"http://127.0.0.1:{port}",
                        body=json.dumps(payload).encode())
    return status, json.loads(raw)


def test_a_local_request_constructs_a_part_and_opens_it(tmp_path, monkeypatch):
    """A local request constructs a part and the viewer serves it."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SECRET)
    client = _FakeClient([PLAN_JSON, GOOD, GOOD])
    with _serving(_workspace(tmp_path), construct_handler=_service(client)) as server:
        status, answer = _local_post(server, {"prompt": "Build a plate"})
        assert status == 200
        assert answer["ok"] is True and answer["passed"] is True
        assert answer["status"] == "ok" and answer["stop_reason"] == "built"
        assert answer["part_id"] == "part0001"
        assert answer["active_revision"] == "r0002"
        assert answer["steps_completed"] == 2 and answer["total_steps"] == 2
        assert answer["failed_step"] == "" and answer["error"] == ""
        assert [step["step_id"]
                for step in answer["steps"]] == ["step_01", "step_02"]
        assert answer["steps"][0]["revision_id"] == "r0001"
        assert answer["steps"][1]["revision_id"] == "r0002"
        assert answer["input_tokens"] == 300 and answer["output_tokens"] == 150
        assert answer["plan"]["summary"] == "base then details"
        assert len(answer["plan"]["steps"]) == 2
        assert "renders" in answer
        code, _, raw = _get(server, "/api/manifest")
        assert code == 200
        assert json.loads(raw)["part_id"] == "part0001"
        code, _, raw = _get(server, "/api/history")
        assert code == 200
        history = json.loads(raw)
        assert history["has_history"] is True
        assert history["active_revision"] == "r0002"
        assert [entry["id"]
                for entry in history["revisions"]] == ["r0001", "r0002"]


def test_plan_only_returns_the_plan_without_building(tmp_path, monkeypatch):
    """A plan_only request returns the plan and never runs a build."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SECRET)
    client = _FakeClient([PLAN_JSON])
    with _serving(_workspace(tmp_path), construct_handler=_service(client)) as server:
        status, answer = _local_post(
            server, {"prompt": "Build a plate", "plan_only": True})
        assert status == 200
        assert answer["status"] == "planned" and answer["stop_reason"] == "plan_only"
        assert answer["steps"] == [] and answer["steps_completed"] == 0
        assert len(answer["plan"]["steps"]) == 2
        assert len(client.requests) == 1


@pytest.mark.parametrize("body", [
    b"", b"   ", b"not json", b"[]", b"\xff\xfe",
    b'{"prompt": 7}', b'{"prompt": ""}', b'{"prompt": "   "}', b"{}",
    b'{"prompt": "x", "max_steps": "two"}',
    b'{"prompt": "x", "max_steps": 1}',
    b'{"prompt": "x", "max_steps": 99}',
    b'{"prompt": "x", "max_steps": true}',
    b'{"prompt": "x", "plan_only": "yes"}',
    b'{"prompt": "x", "render_views": "no"}',
    b'{"prompt": "x", "part_id": ""}',
    b'{"prompt": "x", "part_id": "bad/name"}',
])
def test_a_bad_request_is_refused(tmp_path, body):
    """A body without a usable prompt or options is refused."""
    with _serving(_workspace(tmp_path), construct_handler=_service()) as server:
        port = server.bound_port
        status, raw = _post(server, host=f"127.0.0.1:{port}", body=body)
        assert status == 400
        assert "error" in json.loads(raw)


def test_an_unconfigured_construct_service_is_refused(tmp_path):
    """A viewer without a construct service answers 503."""
    with _serving(_workspace(tmp_path), construct_handler=None) as server:
        status, answer = _local_post(server, {"prompt": "Build a plate"})
        assert status == 503
        assert answer == {"error": "construction is not available"}


def test_a_mid_build_failure_preserves_the_verified_revision(tmp_path, monkeypatch):
    """A failed step returns a structured failure and keeps the prior revision."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SECRET)
    client = _FakeClient([PLAN_JSON, GOOD, BAD])
    with _serving(_workspace(tmp_path), construct_handler=_service(client)) as server:
        status, answer = _local_post(server, {"prompt": "Build a plate"})
        assert status == 200
        assert answer["ok"] is False and answer["passed"] is False
        assert answer["status"] == "error"
        assert answer["failed_step"] == "step_02"
        assert answer["steps_completed"] == 1
        assert answer["active_revision"] == "r0001"
        assert len(answer["steps"]) == 2
        assert answer["steps"][1]["status"] == "error"
        code, _, raw = _get(server, "/api/manifest")
        assert code == 200
        assert json.loads(raw)["part_id"] == "part0001"
        code, _, raw = _get(server, "/api/history")
        assert code == 200
        assert json.loads(raw)["active_revision"] == "r0001"


def test_an_unknown_post_path_is_refused(tmp_path):
    """A POST to another path is refused."""
    with _serving(_workspace(tmp_path), construct_handler=_service()) as server:
        port = server.bound_port
        status, _ = _post(
            server, host=f"127.0.0.1:{port}", body=b"{}", path="/api/other")
        assert status == 404


def test_construct_on_workspace_with_existing_history_replaces_cleanly(
        tmp_path, monkeypatch):
    """A construct on a workspace with a prior part replaces it cleanly."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SECRET)
    workspace = _seeded_workspace(tmp_path)
    client = _FakeClient([PLAN_JSON, GOOD, GOOD])
    with _serving(workspace, construct_handler=_service(client)) as server:
        status, answer = _local_post(server, {"prompt": "Build a plate"})
        assert status == 200
        assert answer["ok"] is True and answer["steps_completed"] == 2
        assert answer["part_id"] == "part0001"
        assert answer["steps"][1]["revision_id"] == "r0002"
        code, _, raw = _get(server, "/api/manifest")
        assert code == 200 and json.loads(raw)["part_id"] == "part0001"
        code, _, raw = _get(server, "/api/history")
        history = json.loads(raw)
        assert (code == 200 and history["active_revision"] == "r0002"
                and [e["id"] for e in history["revisions"]] == ["r0001", "r0002"])
    for revision in ("r0001", "r0002"):
        assert 'part_id = "part0001"' in (
            workspace / "revisions" / revision / "result.toml").read_text()


def test_construct_step1_failure_preserves_existing_history_workspace(
        tmp_path, monkeypatch):
    """A step_01 failure leaves the prior workspace untouched."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", SECRET)
    workspace = _seeded_workspace(tmp_path)
    client = _FakeClient([PLAN_JSON, BAD])
    with _serving(workspace, construct_handler=_service(client)) as server:
        status, answer = _local_post(server, {"prompt": "Build a plate"})
        assert status == 200
        assert answer["ok"] is False and answer["steps_completed"] == 0
        code, _, raw = _get(server, "/api/manifest")
        assert code == 200 and json.loads(raw)["part_id"] == "old0001"
        code, _, raw = _get(server, "/api/history")
        history = json.loads(raw)
        assert (code == 200 and history["active_revision"] == "r0002"
                and [e["id"] for e in history["revisions"]] == ["r0001", "r0002"])

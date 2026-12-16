"""Real loopback tests for the read-only live execution trace endpoint."""
from __future__ import annotations

import contextlib
import http.client
import json
import subprocess
import sys
import threading
from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.trace import TraceRecorder
from aturb.agent.types import ModelResponse
from aturb.packs import load_manifest
from clients.viewer.construct_api import ConstructService
from clients.viewer.edit_api import EditService
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace
from clients.viewer.workspace_swap import replace_managed_entries
from packs.stub.runner import StubRunner

ROOT = Path(__file__).resolve().parents[1]
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\n"
PLAN = json.dumps({"summary": "base then holes", "steps": [
    {"title": "base", "instruction": "build base", "verify_focus": "solid"},
    {"title": "holes", "instruction": "add holes", "verify_focus": "holes"},
]})


def workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "old0001"\nstop_reason = "built"\n', encoding="utf-8")
    return root


@contextlib.contextmanager
def serving(root: Path, service=None, edit_handler=None):
    server = ViewerServer(load_workspace(root), 0, construct_handler=service,
                          edit_handler=edit_handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def request(server, path: str, method: str = "GET", payload=None):
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=20)
    try:
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if body else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_empty_trace_is_read_only(tmp_path):
    root = workspace(tmp_path / "ws")
    before = {path.relative_to(root) for path in root.rglob("*")}
    with serving(root) as server:
        status, payload = request(server, "/api/trace")
    assert status == 200
    assert payload == {"events": [], "latest_seq": 0, "run_id": None,
                       "in_progress": False}
    assert {path.relative_to(root) for path in root.rglob("*")} == before


def test_persisted_trace_filters_after_and_prompts(tmp_path):
    root = workspace(tmp_path / "ws")
    recorder = TraceRecorder(root)
    recorder.record("generate", "llm_request", "request", payload={
        "prompt_text": "secret-free prompt", "prompt_chars": 18})
    recorder.record("generate", "llm_response", "response", payload={
        "response_preview": "answer", "input_tokens": 4, "output_tokens": 2})
    with serving(root) as server:
        status, payload = request(server, "/api/trace?include_prompts=0")
        assert status == 200 and len(payload["events"]) == 2
        assert all("prompt_text" not in event["payload"] and
                   "response_preview" not in event["payload"]
                   for event in payload["events"])
        _, incremental = request(server, "/api/trace?after=1")
    assert incremental["latest_seq"] == 2
    assert [event["seq"] for event in incremental["events"]] == [2]


class BlockingClient:
    def __init__(self):
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def complete(self, request):
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            assert self.release.wait(15)
        return ModelResponse(PLAN if self.calls == 1 else GOOD, 100, 50)


def service(client):
    config = {"active_pack": "stub", "timeouts": {"build_s": 60},
              "agent": {"model": "fake", "api_key_env": "ATURB_TRACE_TEST_KEY",
                        "max_attempts": 1}}
    return ConstructService(
        config_loader=lambda: config, packs_root=ROOT / "packs",
        client_factory=lambda settings, key: client)


def test_live_staged_trace_and_swap(tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_TRACE_TEST_KEY", "test-only-key")
    root = workspace(tmp_path / "ws")
    client = BlockingClient()
    with serving(root, service(client)) as server:
        answer = []
        post = threading.Thread(target=lambda: answer.append(
            request(server, "/api/construct", "POST", {"prompt": "Build a plate"})))
        post.start()
        assert client.entered.wait(10)
        status, live = request(server, "/api/trace")
        assert status == 200 and live["in_progress"] is True
        assert any(event["kind"] == "llm_request" for event in live["events"])
        client.release.set()
        post.join(timeout=25)
        assert not post.is_alive() and answer[0][0] == 200
        _, persisted = request(server, "/api/trace")
    assert persisted["in_progress"] is False
    assert any(event["kind"] == "run_done" for event in persisted["events"])
    assert (root / "trace.jsonl").is_file()


def test_swap_without_staged_trace_preserves_legacy_file(tmp_path):
    root = workspace(tmp_path / "ws")
    staged = workspace(tmp_path / "staged")
    (root / "trace.jsonl").write_text("old trace\n", encoding="utf-8")
    (staged / "result.toml").write_text("new result\n", encoding="utf-8")
    replace_managed_entries(root, staged, ("result.toml", "trace.jsonl"), ())
    assert (root / "result.toml").read_text() == "new result\n"
    assert (root / "trace.jsonl").read_text() == "old trace\n"


def test_construct_api_import_is_lazy():
    code = "import sys; import clients.viewer.construct_api; print('build123d' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip().splitlines()[-1] == "False"


class _FakeClient:
    """A model client that answers with a fixed stub program."""

    def __init__(self):
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return ModelResponse(text=GOOD, input_tokens=100, output_tokens=50)


def _edit_workspace(root: Path) -> Path:
    """Build a verified workspace with the stub pack for edit tests."""
    root.mkdir(parents=True, exist_ok=True)
    pack = load_manifest(ROOT / "packs" / "stub" / "pack.toml")
    result = generate_part(
        "Build a plate", root, _FakeClient(),
        StubRunner(settings={}, pack_dir=pack.pack_dir),
        agent_settings({"agent": {"model": "fake-model"}}), pack,
        timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    return root


def test_edit_then_approve_preserves_trace(tmp_path, monkeypatch):
    """POST /api/edit then POST /api/approve keeps trace.jsonl and serves it."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", "test-only-key")
    root = _edit_workspace(tmp_path / "ws")
    service = EditService(
        config_loader=lambda: {"active_pack": "stub",
                               "timeouts": {"build_s": 60},
                               "agent": {"model": "fake-model",
                                         "api_key_env": "ATURB_AGENT_API_KEY",
                                         "max_attempts": 1}},
        packs_root=ROOT / "packs",
        client_factory=lambda settings, key: _FakeClient())
    with serving(root, edit_handler=service.edit) as server:
        status, edit = request(server, "/api/edit", "POST",
                               {"instruction": "Make the plate 10 mm thick"})
        assert status == 200 and edit["status"] == "pending"
        revision_id = edit["revision_id"]
        status, approve = request(server, "/api/approve", "POST",
                                  {"revision_id": revision_id})
        assert status == 200 and approve["status"] == "approved"
        status, trace = request(server, "/api/trace")
    assert status == 200
    assert (root / "trace.jsonl").is_file()
    assert (root / "trace.jsonl").read_text(encoding="utf-8").strip()
    assert trace["events"], "the trace endpoint served no events after approve"
    assert any(event["kind"] == "run_done" for event in trace["events"])

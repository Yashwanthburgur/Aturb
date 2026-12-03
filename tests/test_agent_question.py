"""Tests for the ASK: clarification reply across prompt, generate, edit, CLI and viewer."""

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
from aturb.agent.prompt import parse_question
from aturb.agent.revisions import load_history, pending_revision
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.cli import main
from aturb.packs import load_manifest
from clients.viewer.edit_api import EditService
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
BAD = "# STUB: fail=syntax_error\n"
QUESTION = "ASK: What diameter in mm?"
QUESTION_TEXT = "What diameter in mm?"
INSTRUCTION = "Make the plate 10 mm thick"
CONFIG = "active_pack = \"stub\"\n\n[timeouts]\nbuild_s = 60\n\n[agent]\nmodel = \"fake-model\"\n"


class _FakeClient:
    def __init__(self, answers: str | list[str] = GOOD):
        self.answers = [answers] if isinstance(answers, str) else list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


class _CountingRunner:
    def __init__(self):
        self.calls = 0
        self._inner = StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)

    def info(self):
        return self._inner.info()

    def build(self, request):
        self.calls += 1
        return self._inner.build(request)


def _settings():
    return agent_settings({"agent": {"model": "fake-model"}})


def _workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(GOOD),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    assert result.status == "ok", result.error
    return workspace


def test_parse_question_returns_the_question():
    assert parse_question(
        "ASK: Which hole diameter do you want?") == "Which hole diameter do you want?"


def test_parse_question_strips_surrounding_whitespace():
    assert parse_question(
        "  ASK: Which hole diameter do you want?  ") == "Which hole diameter do you want?"


def test_parse_question_empty_question_is_none():
    assert parse_question("ASK:   ") is None


def test_parse_question_lowercase_prefix_is_none():
    assert parse_question("ask: lowercase") is None


def test_parse_question_code_fence_is_none():
    assert parse_question("```python\nASK: nope\n```") is None


def test_parse_question_multiline_is_none():
    assert parse_question("ASK: one?\n# code line") is None


def test_parse_question_python_comment_is_none():
    assert parse_question("x = 1\n# ASK: comment\ny = 2") is None


def test_generate_part_question_skips_runner_and_candidate(tmp_path):
    runner = _CountingRunner()
    result = generate_part(
        "Build a plate", tmp_path / "out", _FakeClient(QUESTION),
        runner, _settings(), STUB_PACK, timeout_s=60, part_id="part0001")
    assert result.status == "question"
    assert result.stop_reason == "question"
    assert result.error == QUESTION_TEXT
    assert result.attempts == 1
    assert runner.calls == 0
    assert not list((tmp_path / "out").rglob("*.py"))


def test_generate_part_fenced_reply_is_not_a_question(tmp_path):
    result = generate_part(
        "Build a plate", tmp_path /
        "out", _FakeClient("```python\nASK: nope\n```"),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, part_id="part0001")
    assert result.status != "question"


def test_generate_part_question_after_failed_attempt_accumulates_tokens(tmp_path):
    client = _FakeClient([BAD, QUESTION])
    result = generate_part(
        "Build a plate", tmp_path / "out", client,
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, part_id="part0001")
    assert result.status == "question"
    assert result.attempts == 2
    assert result.input_tokens == 200
    assert result.output_tokens == 100


@pytest.mark.parametrize("require_approval", [True, False])
def test_edit_part_question_leaves_workspace_unchanged(tmp_path, require_approval):
    workspace = _workspace(tmp_path)
    result = edit_part(
        workspace, INSTRUCTION, _FakeClient(QUESTION),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, require_approval=require_approval)
    assert result.status == "question"
    assert result.question == QUESTION_TEXT
    assert result.promoted is False
    assert result.active_revision == "r0001"
    assert result.revision_id == ""
    assert result.change_report is None
    history = load_history(workspace)
    assert len(history.revisions) == 1
    assert pending_revision(history) is None
    assert not (workspace / "revisions" / "r0002").exists()
    follow = edit_part(
        workspace, INSTRUCTION, _FakeClient(GOOD),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, require_approval=require_approval)
    assert follow.status in ("ok", "pending")


def test_edit_cli_prints_question_and_exits_zero(tmp_path, monkeypatch, capsys):
    workspace = _workspace(tmp_path)
    config = tmp_path / "aturb.toml"
    config.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr("aturb.cli._model_client",
                        lambda settings: _FakeClient(QUESTION))
    code = main(["edit", str(workspace), INSTRUCTION, "--config", str(config)])
    out = capsys.readouterr().out
    assert code == 0
    assert f"QUESTION: {QUESTION_TEXT}" in out


def _service(client):
    config = {"active_pack": "stub", "timeouts": {"build_s": 60},
              "agent": {"model": "fake-model", "api_key_env": "ATURB_AGENT_API_KEY",
                        "max_attempts": 3}}
    return EditService(
        config_loader=lambda: config, packs_root=REPO_ROOT / "packs",
        client_factory=lambda settings, api_key: client, lock=None)


@contextlib.contextmanager
def _serving(workspace, service):
    instance = ViewerServer(load_workspace(workspace), 0,
                            edit_handler=service.edit, rollback_handler=service.rollback)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)


def _request(server, method, path, body=None):
    connection = http.client.HTTPConnection(
        "127.0.0.1", server.bound_port, timeout=20)
    try:
        connection.putrequest(method, path, skip_host=True)
        connection.putheader("Host", f"127.0.0.1:{server.bound_port}")
        if body is not None:
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body or b"")
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_viewer_edit_question_returns_200_and_leaves_history(tmp_path, monkeypatch):
    monkeypatch.setenv("ATURB_AGENT_API_KEY", "TEST_QUESTION_SECRET")
    workspace = _workspace(tmp_path)
    client = _FakeClient([QUESTION, GOOD])
    service = _service(client)
    with _serving(workspace, service) as server:
        status, body = _request(server, "POST", "/api/edit",
                                json.dumps({"instruction": INSTRUCTION}).encode("utf-8"))
        assert status == 200
        assert body["status"] == "question"
        assert body["question"] == QUESTION_TEXT
        assert body["change_report"] is None
        _, history = _request(server, "GET", "/api/history")
        assert history["active_revision"] == "r0001"
        assert history["pending_revision"] is None
        status2, body2 = _request(server, "POST", "/api/edit",
                                  json.dumps({"instruction": INSTRUCTION}).encode("utf-8"))
        assert status2 == 200
        assert body2["status"] in ("pending", "ok")

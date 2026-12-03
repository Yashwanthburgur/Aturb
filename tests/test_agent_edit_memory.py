"""Tests for the session memory of the edit requirement."""

from __future__ import annotations

from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.edit import (
    _recent_edit_instructions,
    compose_edit_requirement,
    edit_part,
)
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import load_history, pending_revision, reject_revision
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
BAD = "# STUB: fail=syntax_error\n"
INSTRUCTION = "Make the plate 10 mm thick"


class _FakeClient:
    def __init__(self, answers=GOOD):
        self.answers = [answers] if isinstance(answers, str) else list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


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


def _edit(workspace, client, instruction, require_approval=False):
    return edit_part(
        workspace, instruction, client,
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, require_approval=require_approval)


def test_fresh_workspace_has_no_memory_block(tmp_path):
    workspace = _workspace(tmp_path)
    client = _FakeClient(GOOD)
    _edit(workspace, client, INSTRUCTION)
    assert "Earlier changes in this session" not in client.requests[0].prompt


def test_sequential_ok_edits_include_memory_oldest_first(tmp_path):
    workspace = _workspace(tmp_path)
    client = _FakeClient(GOOD)
    for i in range(1, 8):
        _edit(workspace, client, f"change {i}")
    prompt = client.requests[-1].prompt
    assert "Earlier changes in this session (oldest first):" in prompt
    for i in range(2, 7):
        assert f"- change {i}" in prompt
    assert "- change 1" not in prompt
    positions = [prompt.index(f"- change {i}") for i in range(2, 7)]
    assert positions == sorted(positions)


def test_rejected_and_error_revisions_are_excluded(tmp_path):
    workspace = _workspace(tmp_path)
    _edit(workspace, _FakeClient(GOOD), "ok change")
    _edit(workspace, _FakeClient(BAD), "bad change")
    _edit(workspace, _FakeClient(GOOD), "pending change", require_approval=True)
    reject_revision(workspace, "r0004")
    client = _FakeClient(GOOD)
    _edit(workspace, client, "final change")
    prompt = client.requests[0].prompt
    assert "- ok change" in prompt
    assert "bad change" not in prompt
    assert "pending change" not in prompt


def test_pending_revision_is_excluded_from_memory(tmp_path):
    workspace = _workspace(tmp_path)
    _edit(workspace, _FakeClient(GOOD), "ok change")
    _edit(workspace, _FakeClient(GOOD), "pending change", require_approval=True)
    history = load_history(workspace)
    assert pending_revision(history) is not None
    recent = _recent_edit_instructions(history)
    assert "ok change" in recent
    assert "pending change" not in recent


def test_compose_edit_requirement_recent_empty_is_byte_identical():
    source = "LENGTH_MM = 120.0\n"
    manifest = {"part_id": "part0001"}
    without = compose_edit_requirement("do it", source, manifest)
    with_empty = compose_edit_requirement("do it", source, manifest, recent=())
    assert without == with_empty

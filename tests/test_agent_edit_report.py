"""Tests for the change report of an edit.

The offline suite uses the stub pack and a canned client, so it never calls a
model and never needs a design system. The stub pack copies a packaged fixture
STEP, so the report of a change is measured from a real exported STEP.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aturb.agent import edit as edit_module
from aturb.agent.change_report import read_change_report
from aturb.agent.config import agent_settings
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import load_history, pending_revision
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
PART_ID = "part0001"
GOOD = ("# --- PARAMS ---\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
        "# --- END PARAMS ---\n")
CHANGED = ("# --- PARAMS ---\nLENGTH_MM = 130.0\nWIDTH_MM = 60.0\n"
           "# --- END PARAMS ---\n")
BAD = "# STUB: fail=syntax_error\n"
INSTRUCTION = "Make the plate longer"


class _FakeClient:
    """A model client that answers with a canned candidate."""

    def __init__(self, answer: str = CHANGED):
        self.answer = answer
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(
            text=self.answer, input_tokens=100, output_tokens=50)


def _runner() -> StubRunner:
    """Return the runner of the stub pack."""
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings(**overrides) -> dict:
    """Return the agent settings of the tests."""
    settings = agent_settings({"agent": {"model": "fake-model"}})
    settings.update(overrides)
    return settings


def _workspace(tmp_path: Path) -> Path:
    """Build a plain workspace with the stub pack."""
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(GOOD), _runner(), _settings(),
        STUB_PACK, timeout_s=60, part_id=PART_ID)
    write_generate_manifest(result)
    assert result.status == "ok", result.error
    return workspace


def _edit(workspace: Path, client, **overrides):
    """Run one edit of a workspace with the stub pack."""
    return edit_part(workspace, INSTRUCTION, client, _runner(),
                     _settings(**overrides), STUB_PACK, timeout_s=60)


def test_a_successful_edit_writes_its_change_report(tmp_path):
    """The report of a verified edit is written into the new revision."""
    workspace = _workspace(tmp_path)

    result = _edit(workspace, _FakeClient(CHANGED))

    assert result.status == "ok" and result.promoted is True
    assert result.change_report is not None
    assert result.change_report.param_changes == (
        ("LENGTH_MM", "120.0", "130.0"),)
    assert (result.revision_dir / "change_report.toml").is_file()
    assert read_change_report(result.revision_dir) == result.change_report


def test_a_failed_edit_writes_no_change_report(tmp_path):
    """A candidate that did not verify has no report at all."""
    workspace = _workspace(tmp_path)

    result = _edit(workspace, _FakeClient(BAD), max_attempts=1)

    assert result.status == "error" and result.promoted is False
    assert result.change_report is None
    assert not (result.revision_dir / "change_report.toml").exists()


def test_a_report_that_cannot_be_built_becomes_a_warning(tmp_path, monkeypatch):
    """A report that cannot be built never fails the edit."""
    workspace = _workspace(tmp_path)

    def refuse(parent_dir, candidate_dir):
        raise ValueError("the candidate cannot be measured")

    monkeypatch.setattr(edit_module, "build_change_report", refuse)
    result = _edit(workspace, _FakeClient(CHANGED))

    assert result.status == "ok" and result.promoted is True
    assert result.change_report is not None
    assert result.change_report.warnings == (
        "the candidate cannot be measured",)
    assert read_change_report(result.revision_dir) == result.change_report


@pytest.mark.parametrize("require_approval", [False, True])
def test_a_report_that_cannot_be_written_stops_the_promotion(
        tmp_path, monkeypatch, require_approval):
    """A candidate without a persisted report is never promoted."""
    workspace = _workspace(tmp_path)

    def refuse(revision_dir, report):
        raise OSError("the disk is full")

    monkeypatch.setattr(edit_module, "write_change_report", refuse)
    result = edit_part(
        workspace, INSTRUCTION, _FakeClient(CHANGED), _runner(), _settings(),
        STUB_PACK, timeout_s=60, require_approval=require_approval)

    assert result.status == "error" and result.promoted is False
    assert result.change_report is None
    assert "the disk is full" in result.error
    history = load_history(workspace)
    assert history.active_revision == "r0001"
    assert history.revisions[-1].status == "error"
    assert pending_revision(history) is None

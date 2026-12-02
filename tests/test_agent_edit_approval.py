"""Tests for the approval state machine of the revision history.

The offline suite uses the stub pack and a canned client, so it never calls a
model and never needs a design system. A revision that waits for approval
blocks every other edit, and only the approval or the rejection of that one
revision sets the workspace free again.
"""

from __future__ import annotations

import shutil
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import (
    RevisionEntry,
    RevisionError,
    approve_revision,
    is_verified_manifest,
    load_history,
    pending_revision,
    reject_revision,
    rollback_revision,
    write_history,
)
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
    """A model client that answers with a canned candidate and records prompts."""

    def __init__(self, answer: str = CHANGED):
        self.answer = answer
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(text=self.answer, input_tokens=100, output_tokens=50)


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


def _edit(workspace: Path, client, *, require_approval: bool = False, **overrides):
    """Run one edit of a workspace with the stub pack."""
    return edit_part(workspace, INSTRUCTION, client, _runner(),
                     _settings(**overrides), STUB_PACK, timeout_s=60,
                     require_approval=require_approval)


def _manifest(folder: Path) -> dict:
    """Return the manifest of a revision folder."""
    with (folder / "result.toml").open("rb") as handle:
        return tomllib.load(handle)


def _snapshot(folder: Path) -> dict[str, bytes]:
    """Return the bytes of every file under a folder."""
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def test_an_edit_without_approval_is_promoted(tmp_path):
    """The default edit promotes the candidate as soon as it verifies."""
    workspace = _workspace(tmp_path)
    result = _edit(workspace, _FakeClient(CHANGED))
    assert result.status == "ok" and result.promoted is True
    assert result.active_revision == "r0002"
    assert result.change_report is not None
    assert load_history(workspace).active_revision == "r0002"


def test_an_edit_with_approval_waits_for_the_approval(tmp_path):
    """A candidate that waits for approval never becomes the active one."""
    workspace = _workspace(tmp_path)
    result = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    assert result.status == "pending" and result.promoted is False
    assert result.active_revision == "r0001"
    assert result.change_report is not None
    assert (result.revision_dir / "change_report.toml").is_file()
    manifest = _manifest(result.revision_dir)
    assert manifest["status"] == "ok"
    assert is_verified_manifest(manifest)
    history = load_history(workspace)
    assert history.active_revision == "r0001"
    assert history.revisions[-1].status == "pending"
    waiting = pending_revision(history)
    assert waiting is not None
    assert waiting.id == "r0002"


def test_an_invalid_candidate_leaves_no_pending_revision(tmp_path):
    """A candidate that did not verify is an error and waits for nothing."""
    workspace = _workspace(tmp_path)
    result = _edit(workspace, _FakeClient(BAD), require_approval=True,
                   max_attempts=1)
    assert result.status == "error" and result.promoted is False
    assert result.active_revision == "r0001"
    history = load_history(workspace)
    assert history.active_revision == "r0001"
    assert history.revisions[-1].status == "error"
    assert pending_revision(history) is None


def test_an_approved_revision_becomes_the_active_one(tmp_path):
    """The approval of a pending revision promotes it."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    history = approve_revision(workspace, pending.revision_id)
    assert history.active_revision == "r0002"
    assert history.revisions[-1].status == "ok"
    assert load_history(workspace).active_revision == "r0002"
    assert pending_revision(load_history(workspace)) is None


def test_an_approval_survives_a_restart(tmp_path):
    """The pending state is on disk, so a fresh process can approve it."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    reloaded = load_history(workspace)
    assert reloaded.revisions[-1].status == "pending"
    history = approve_revision(workspace, pending.revision_id)
    assert history.active_revision == "r0002"
    assert load_history(workspace).revisions[-1].status == "ok"


def test_only_a_pending_revision_can_be_approved(tmp_path):
    """An approved revision and an unknown revision are both refused."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    approve_revision(workspace, pending.revision_id)
    with pytest.raises(RevisionError):
        approve_revision(workspace, pending.revision_id)
    with pytest.raises(RevisionError):
        approve_revision(workspace, "r9999")


def test_a_rejected_revision_can_never_be_approved(tmp_path):
    """A rejected revision stays rejected."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    reject_revision(workspace, pending.revision_id)
    with pytest.raises(RevisionError):
        approve_revision(workspace, pending.revision_id)


def test_a_candidate_without_a_verified_manifest_is_never_approved(tmp_path):
    """The approval checks the manifest of the candidate."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    manifest = pending.revision_dir / "result.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            'status = "ok"', 'status = "error"'), encoding="utf-8")
    with pytest.raises(RevisionError):
        approve_revision(workspace, pending.revision_id)
    assert load_history(workspace).active_revision == "r0001"


def test_a_pending_revision_with_a_stale_parent_is_never_approved(tmp_path):
    """The approval needs the parent of the pending revision to be active."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    history = load_history(workspace)
    entries = tuple(
        replace(entry, parent="r0000") if entry.id == pending.revision_id
        else entry for entry in history.revisions)
    write_history(workspace, replace(history, revisions=entries))
    with pytest.raises(RevisionError):
        approve_revision(workspace, pending.revision_id)
    assert load_history(workspace).active_revision == "r0001"


def test_a_rejected_revision_keeps_the_active_revision(tmp_path):
    """The rejection never deletes the revision and never moves the active one."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    folder = pending.revision_dir
    history = reject_revision(workspace, pending.revision_id)
    assert history.active_revision == "r0001"
    assert history.revisions[-1].status == "rejected"
    assert folder.is_dir()
    assert (folder / "result.toml").is_file()
    assert (folder / "change_report.toml").is_file()
    with pytest.raises(RevisionError):
        approve_revision(workspace, pending.revision_id)
    with pytest.raises(RevisionError):
        reject_revision(workspace, pending.revision_id)


def test_a_history_with_two_pending_revisions_is_refused(tmp_path):
    """A history that waits for two approvals is inconsistent."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    shutil.copytree(pending.revision_dir, workspace / "revisions" / "r0003")
    history = load_history(workspace)
    entry = RevisionEntry(
        id="r0003", parent="r0001", kind="edit", status="pending",
        stop_reason="built", instruction=INSTRUCTION, attempts=1,
        prompt_version="", rel_dir="revisions/r0003")
    write_history(workspace, replace(
        history, revisions=history.revisions + (entry,)))
    with pytest.raises(RevisionError):
        pending_revision(load_history(workspace))
    with pytest.raises(RevisionError):
        approve_revision(workspace, "r0002")
    with pytest.raises(RevisionError):
        reject_revision(workspace, "r0002")
    with pytest.raises(RevisionError):
        rollback_revision(workspace, "r0001")
    with pytest.raises(RevisionError):
        _edit(workspace, _FakeClient(CHANGED))


def test_a_pending_revision_blocks_every_other_edit(tmp_path):
    """One pending revision at a time: the second edit changes nothing."""
    workspace = _workspace(tmp_path)
    _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    before = _snapshot(workspace)
    client = _FakeClient(CHANGED)
    with pytest.raises(RevisionError):
        _edit(workspace, client)
    assert client.requests == []
    assert _snapshot(workspace) == before
    assert not (workspace / "revisions" / "r0003").exists()
    with pytest.raises(RevisionError):
        rollback_revision(workspace, "r0001")


def test_an_edit_succeeds_again_after_the_pending_revision_is_settled(tmp_path):
    """The workspace is editable again once the pending revision is settled."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    reject_revision(workspace, pending.revision_id)
    result = _edit(workspace, _FakeClient(CHANGED))
    assert result.status == "ok" and result.promoted is True
    assert result.revision_id == "r0003"


def test_a_new_edit_is_built_from_the_active_revision(tmp_path):
    """A rejected revision is never the parent of the next one."""
    workspace = _workspace(tmp_path)
    pending = _edit(workspace, _FakeClient(CHANGED), require_approval=True)
    reject_revision(workspace, pending.revision_id)
    client = _FakeClient(CHANGED)
    result = _edit(workspace, client)
    assert result.revision_id == "r0003"
    assert result.parent_revision == "r0001"
    assert load_history(workspace).revisions[-1].parent == "r0001"
    prompt = client.requests[0].prompt
    assert "LENGTH_MM = 120.0" in prompt
    assert "LENGTH_MM = 130.0" not in prompt

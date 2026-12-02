"""Tests for the seeding of an editable workspace from an existing part file.

The seed never calls a model: it copies a part file into a fresh workspace,
builds it through the stub pack and measures the exported STEP. The workspace
that comes out must be a verified one, ready for the edit command.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aturb.agent.edit import edit_part
from aturb.agent.generate import GenerateResult
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    is_verified_manifest,
    load_history,
    read_manifest,
)
from aturb.agent.seed import seed_workspace
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
PART_ID = "plt0001"

SEED_SOURCE = """\
# --- PARAMS ---
LENGTH_MM = 120.0
WIDTH_MM = 60.0
# --- END PARAMS ---
"""

EDITED_SOURCE = """\
# --- PARAMS ---
LENGTH_MM = 130.0
WIDTH_MM = 60.0
# --- END PARAMS ---
"""

FAILING_SOURCE = "# STUB: fail=syntax_error\n"


class _FakeClient:
    """A model client that answers with a canned candidate."""

    def __init__(self, answer: str = EDITED_SOURCE):
        self.answer = answer
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(text=self.answer, input_tokens=100, output_tokens=50)


def _runner() -> StubRunner:
    """Return the runner of the stub pack."""
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings() -> dict:
    """Return the agent settings of the tests."""
    return {"model": "fake-model", "max_attempts": 3}


def _part_file(tmp_path: Path, text: str = SEED_SOURCE) -> Path:
    """Write a part file and return its path."""
    path = tmp_path / "plt0001_base_plate.py"
    path.write_text(text, encoding="utf-8")
    return path


def _seed(tmp_path: Path, text: str = SEED_SOURCE):
    """Seed a workspace and return the result and the workspace folder."""
    workspace = tmp_path / "workspace"
    result = seed_workspace(
        _part_file(tmp_path, text), workspace, PART_ID, _runner(), STUB_PACK,
        timeout_s=60)
    return result, workspace


def test_a_seeded_workspace_is_verified(tmp_path):
    """A seeded workspace is a verified one, built without a model."""
    result, workspace = _seed(tmp_path)

    assert isinstance(result, GenerateResult)
    assert result.status == "ok"
    assert result.stop_reason == "seeded"
    assert result.attempts == 0
    assert result.input_tokens == 0
    assert result.output_tokens == 0
    assert result.cost_usd == 0.0
    assert result.prompt_version == ""
    assert result.part_id == PART_ID
    assert result.geometry is not None
    assert result.geometry.is_valid
    assert result.geometry.is_single_solid
    assert (workspace / "result.toml").is_file()


def test_the_seed_uses_the_layout_of_the_generation(tmp_path):
    """The candidate and the build outputs sit where the generation puts them."""
    _, workspace = _seed(tmp_path)

    assert (workspace / "project" / "parts" /
            "plt0001_candidate.stub").is_file()
    assert (workspace / "project" / "out" / "plt0001" /
            "plt0001.step").is_file()


def test_a_seeded_workspace_has_a_verified_first_revision(tmp_path):
    """The seeded workspace holds an active revision that verifies."""
    result, workspace = _seed(tmp_path)

    history = load_history(workspace)
    assert result.status == "ok"
    assert history.active_revision == "r0001"
    assert (workspace / "history.toml").is_file()
    revision = workspace / "revisions" / "r0001"
    manifest = read_manifest(revision / MANIFEST_FILE_NAME)
    assert is_verified_manifest(manifest, revision)


def test_a_seeded_workspace_can_be_edited(tmp_path):
    """The edit command works on a seeded workspace and reports the change."""
    _, workspace = _seed(tmp_path)

    result = edit_part(
        workspace, "Make the plate longer", _FakeClient(), _runner(),
        _settings(), STUB_PACK, timeout_s=60, require_approval=True)

    assert result.status == "pending"
    assert result.revision_id == "r0002"
    assert result.parent_revision == "r0001"
    assert result.change_report is not None
    assert result.change_report.param_changes
    assert (workspace / "revisions" / "r0002" /
            "change_report.toml").is_file()
    assert load_history(workspace).active_revision == "r0001"


def test_a_missing_part_file_raises(tmp_path):
    """A part file that does not exist is refused."""
    with pytest.raises(ValueError):
        seed_workspace(
            tmp_path / "nowhere.py", tmp_path / "workspace", PART_ID,
            _runner(), STUB_PACK, timeout_s=60)


def test_an_unsafe_part_id_raises(tmp_path):
    """A part ID that is not a safe name is refused."""
    with pytest.raises(ValueError):
        seed_workspace(
            _part_file(tmp_path), tmp_path / "workspace", "../escape",
            _runner(), STUB_PACK, timeout_s=60)


def test_a_failed_build_leaves_no_verified_history(tmp_path):
    """A build that fails is an error result and never a verified history."""
    result, workspace = _seed(tmp_path, FAILING_SOURCE)

    assert result.status == "error"
    assert result.stop_reason == "build_failed"
    assert result.failure_kind == "syntax_error"
    assert not (workspace / "history.toml").exists()
    assert not (workspace / "revisions").exists()

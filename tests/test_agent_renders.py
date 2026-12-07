"""Tests for the renders of a verified build.

The stub pack builds a real STEP file, so the renders are real images. The
tests check that a verified build writes the views and the contact sheet,
that the manifest records them, that a disabled setting skips them, that
revisions keep them, and that a render failure never fails the build.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    is_verified_manifest,
    read_manifest,
)
from aturb.agent.seed import seed_workspace
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
PART_ID = "part0001"
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
SEED_SOURCE = "# --- PARAMS ---\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n"
INSTRUCTION = "Make the plate 10 mm thick"


class _FakeClient:
    """A model client that answers with a canned candidate."""

    def __init__(self, answer: str = GOOD):
        self.answer = answer
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(
            text=self.answer, input_tokens=100, output_tokens=50)


def _runner() -> StubRunner:
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings(**overrides) -> dict:
    settings = agent_settings({"agent": {"model": "fake-model"}})
    settings.update(overrides)
    return settings


def _generate(tmp_path: Path, **overrides):
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(), _runner(),
        _settings(**overrides), STUB_PACK, timeout_s=60, part_id=PART_ID)
    write_generate_manifest(result)
    return result, workspace


def _manifest(folder: Path) -> dict:
    with (folder / MANIFEST_FILE_NAME).open("rb") as handle:
        return tomllib.load(handle)


def test_generation_creates_renders_and_manifest_table(tmp_path):
    result, workspace = _generate(tmp_path)

    assert result.status == "ok"
    for name in ("iso", "front", "top", "right", "sheet"):
        assert (workspace / "renders" / f"{name}.png").is_file()
    manifest = _manifest(workspace)
    assert manifest["renders"] == {
        "iso": "renders/iso.png",
        "front": "renders/front.png",
        "top": "renders/top.png",
        "right": "renders/right.png",
        "sheet": "renders/sheet.png",
    }


def test_render_views_false_skips_renders(tmp_path):
    result, workspace = _generate(tmp_path, render_views=False)

    assert result.status == "ok"
    assert not (workspace / "renders").exists()
    assert "renders" not in _manifest(workspace)


def test_edit_revision_preserves_renders(tmp_path):
    _, workspace = _generate(tmp_path)

    edit = edit_part(workspace, INSTRUCTION, _FakeClient(), _runner(),
                     _settings(), STUB_PACK, timeout_s=60)

    assert edit.status == "ok"
    revision = workspace / "revisions" / edit.revision_id
    for name in ("iso", "front", "top", "right", "sheet"):
        assert (revision / "renders" / f"{name}.png").is_file()
    manifest = _manifest(revision)
    assert manifest["renders"]["iso"] == "renders/iso.png"
    assert manifest["renders"]["sheet"] == "renders/sheet.png"


def test_pending_revision_preserves_renders(tmp_path):
    _, workspace = _generate(tmp_path)

    edit = edit_part(workspace, INSTRUCTION, _FakeClient(), _runner(),
                     _settings(), STUB_PACK, timeout_s=60,
                     require_approval=True)

    assert edit.status == "pending"
    revision = workspace / "revisions" / edit.revision_id
    for name in ("iso", "front", "top", "right", "sheet"):
        assert (revision / "renders" / f"{name}.png").is_file()
    manifest = _manifest(revision)
    assert manifest["renders"]["iso"] == "renders/iso.png"


def test_seeded_workspace_includes_renders(tmp_path):
    part_file = tmp_path / "plt0001_base_plate.py"
    part_file.write_text(SEED_SOURCE, encoding="utf-8")
    workspace = tmp_path / "workspace"

    result = seed_workspace(part_file, workspace, "plt0001", _runner(),
                            STUB_PACK, timeout_s=60,
                            settings=_settings())

    assert result.status == "ok"
    for name in ("iso", "front", "top", "right", "sheet"):
        assert (workspace / "renders" / f"{name}.png").is_file()
    manifest = _manifest(workspace)
    assert manifest["renders"]["sheet"] == "renders/sheet.png"


def test_render_exception_degrades_to_manifest_warning(tmp_path, monkeypatch):
    import aturb.verify.render as render_module

    def boom(*args, **kwargs):
        raise RuntimeError("render exploded")

    monkeypatch.setattr(render_module, "render_views", boom)
    result, workspace = _generate(tmp_path)

    assert result.status == "ok"
    assert not (workspace / "renders").exists()
    manifest = _manifest(workspace)
    assert "renders" not in manifest
    assert any("renders failed" in warning
               for warning in manifest["render_warnings"])


def test_legacy_manifest_without_renders_still_loads(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "result.toml").write_text(
        'status = "ok"\n'
        'part_id = "part0001"\n'
        'stop_reason = "built"\n'
        'is_valid = true\n'
        'is_single_solid = true\n'
        'part_file = "project/parts/part0001_candidate.stub"\n',
        encoding="utf-8")
    (workspace / "project" / "parts").mkdir(parents=True)
    (workspace / "project" / "parts" / "part0001_candidate.stub").write_text(
        GOOD, encoding="utf-8")

    manifest = read_manifest(workspace / MANIFEST_FILE_NAME)

    assert "renders" not in manifest
    assert is_verified_manifest(manifest, workspace)

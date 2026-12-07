"""Seed an editable workspace from an existing part file, without a model.

A seed takes a part file that already exists, copies it into a fresh workspace,
builds it through the active pack and measures the exported STEP. The workspace
that comes out is a verified one: it holds a manifest, a revision history and
an active revision, so the edit command can work on it at once.

The seed never calls a model. It reuses the same build request, the same
measurements and the same manifest as the generation, so a seeded workspace and
a generated one are the same kind of workspace.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from aturb.agent.conventions import check_conventions
from aturb.agent.generate import (
    OUTPUTS,
    PART_ID_RE,
    GenerateResult,
    render_workspace_views,
)
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    ensure_history,
    is_verified_manifest,
    read_manifest,
)
from aturb.agent.workspace import write_candidate
from aturb.contract.runner import Runner
from aturb.contract.types import BuildRequest, FailureKind
from aturb.evals.judge import sanitize_text, summarize_geometry
from aturb.packs import PackManifest
from aturb.verify.step import StepLoadError, load_step
from aturb.workspace.paths import PathEscapeError, resolve_inside

PROJECT_DIR_NAME = "project"
PARTS_DIR_NAME = "parts"
OUT_DIR_NAME = "out"


def seed_workspace(
    part_file: Path,
    out_dir: Path,
    part_id: str,
    runner: Runner,
    pack: PackManifest,
    timeout_s: int,
    settings: dict | None = None,
) -> GenerateResult:
    """Seed a workspace from one part file and return what it produced.

    The part file is copied into the workspace as the candidate of the part,
    the candidate is built through the runner and the exported STEP is
    measured. A verified workspace gets its revision history, so the edit
    command can work on it at once.

    A missing or unreadable part file and an unsafe part ID raise
    ``ValueError``. A build that fails and a STEP that is not a valid single
    solid return an error result instead, and such a workspace never gets a
    revision history.
    """
    part_file = Path(part_file)
    part_id = check_part_id(part_id)
    text = _read_source(part_file)
    workspace = Path(out_dir).resolve()
    project = workspace / PROJECT_DIR_NAME
    try:
        (project / PARTS_DIR_NAME).mkdir(parents=True, exist_ok=True)
        (project / OUT_DIR_NAME).mkdir(parents=True, exist_ok=True)
        part_path = write_candidate(
            project, part_id, pack.part_extension, text)
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"the workspace {workspace} could not be prepared: {exc}") from exc
    result = _build_and_measure(
        workspace, project, part_path, text, part_id, runner, pack, timeout_s,
        settings)
    write_generate_manifest(result)
    if result.status == "ok":
        manifest = read_manifest(workspace / MANIFEST_FILE_NAME)
        if is_verified_manifest(manifest, workspace):
            ensure_history(workspace)
    return result


def check_part_id(part_id: str) -> str:
    """Return the part ID when it is a safe name, or raise ``ValueError``.

    The rule is the one of the generation: a part ID starts with a letter or a
    digit, holds only letters, digits, ``_`` and ``-``, and is never a path.
    """
    if (not isinstance(part_id, str) or not PART_ID_RE.fullmatch(part_id)
            or ".." in part_id or "/" in part_id or "\\" in part_id):
        raise ValueError(f"the part ID {part_id!r} is not a safe name")
    return part_id


def _read_source(part_file: Path) -> str:
    """Return the text of the part file, or raise ``ValueError``."""
    if not part_file.is_file():
        raise ValueError(f"the part file {part_file} does not exist")
    try:
        return part_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError(
            f"the part file {part_file} could not be read: {exc}") from exc


def _build_and_measure(workspace: Path, project: Path, part_path: Path,
                       text: str, part_id: str, runner: Runner,
                       pack: PackManifest, timeout_s: int,
                       settings: dict | None = None) -> GenerateResult:
    """Build the candidate of the workspace and measure the exported STEP."""
    out_part = project / OUT_DIR_NAME / part_id
    try:
        if out_part.exists():
            shutil.rmtree(out_part)
        out_part.mkdir(parents=True, exist_ok=False)
        request = BuildRequest(
            project_root=str(project), part_id=part_id,
            language=runner.info().language, outputs=OUTPUTS,
            timeout_s=timeout_s)
        build = runner.build(request)
    except Exception as exc:
        return GenerateResult(
            status="error", part_id=part_id, workspace=workspace,
            part_path=part_path, build_status="failed",
            failure_kind=FailureKind.RUNNER_CRASH.value,
            stop_reason="build_failed",
            error=sanitize_text(f"the build failed: {exc}"))

    if build.status != "ok":
        kind = (build.failure_kind.value
                if build.failure_kind is not None else "")
        return GenerateResult(
            status="error", part_id=part_id, workspace=workspace,
            part_path=part_path, build_status=build.status, failure_kind=kind,
            stop_reason="build_failed", error=sanitize_text(build.error_text))

    native_path = _artifact(project, build.artifacts.get("native"))
    step_path = _artifact(project, build.artifacts.get("step"))
    if step_path is None:
        return GenerateResult(
            status="error", part_id=part_id, workspace=workspace,
            part_path=part_path, native_path=native_path, build_status="failed",
            failure_kind=FailureKind.EXPORT_FAILED.value,
            stop_reason="verification_failed",
            error="the build produced no STEP file")
    try:
        model = load_step(step_path)
    except StepLoadError as exc:
        return GenerateResult(
            status="error", part_id=part_id, workspace=workspace,
            part_path=part_path, native_path=native_path, build_status="failed",
            failure_kind=FailureKind.INVALID_GEOMETRY.value,
            stop_reason="verification_failed",
            error=sanitize_text(f"the STEP file could not be read: {exc}"))

    geometry = summarize_geometry(model)
    conventions = tuple(check_conventions(part_id, pack.part_extension, text))
    if geometry.is_valid and geometry.is_single_solid:
        renders, render_warnings = render_workspace_views(
            workspace, step_path, settings or {})
        return GenerateResult(
            status="ok", part_id=part_id, workspace=workspace,
            part_path=part_path, step_path=step_path, native_path=native_path,
            build_status=build.status, geometry=geometry,
            conventions=conventions, attempts=0, input_tokens=0,
            output_tokens=0, cost_usd=0.0, prompt_version="",
            stop_reason="seeded", renders=renders,
            render_warnings=render_warnings)
    return GenerateResult(
        status="error", part_id=part_id, workspace=workspace,
        part_path=part_path, step_path=step_path, native_path=native_path,
        build_status=build.status, geometry=geometry, conventions=conventions,
        attempts=0, input_tokens=0, output_tokens=0, cost_usd=0.0,
        prompt_version="", stop_reason="verification_failed",
        error="the exported STEP is invalid or not a single solid")


def _artifact(project: Path, relative: str | None) -> Path | None:
    """Return the path of one build artifact inside the project, or None."""
    if not relative:
        return None
    try:
        path = resolve_inside(project, relative)
        if not path.is_file():
            return None
    except (PathEscapeError, OSError, ValueError):
        return None
    return path

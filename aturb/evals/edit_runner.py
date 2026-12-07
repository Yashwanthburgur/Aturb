"""Run one edit task of an evaluation set and record what it produced.

The runner seeds a fresh workspace from the starting part of the task, asks the
model for the edit, grades the promoted revision against the expectations of
the task and writes a portable record of the run.

Every failure is a record and never an exception: a task that cannot be
seeded, an edit that was not promoted and checks that did not pass all give a
record that says what happened.

The agent modules are imported inside the helpers, so importing this module
never starts a CAD.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from aturb.agent.change_report import format_change_report
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    RevisionError,
    active_revision_dir,
    read_manifest,
    read_part_source,
)
from aturb.agent.types import ModelClient
from aturb.contract.runner import Runner
from aturb.evals.edit_grade import MAX_SCORE, grade_edit
from aturb.evals.edit_task import EditTask
from aturb.packs import PackManifest
from aturb.workspace.io import atomic_write_text

RESULT_FILE_NAME = "eval_result.toml"
WORKSPACE_DIR_NAME = "workspace"
NOT_PROMOTED = "edit_not_promoted"
SEED_FAILED = "seed_failed"
EDIT_FAILED = "edit_failed"


@dataclass(frozen=True)
class EditRunRecord:
    """The record of one run of one edit task.

    ``status`` is ``pass``, ``fail`` or ``error``: a run whose checks all
    passed is a pass, a run whose checks did not pass is a fail, and a run that
    never produced a graded revision is an error.
    """

    task_id: str
    part_id: str
    status: str
    passed: bool
    score: float
    max_score: float
    promoted: bool
    attempts: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    stop_reason: str
    error: str
    failed_checks: tuple[str, ...]
    drifted_params: tuple[str, ...]
    change_report_text: str
    output_tokens_ratio: float
    source_lines: int
    workspace_dir: Path
    result_file: Path


def run_edit_task(
    task: EditTask,
    results_dir: Path,
    client: ModelClient,
    runner: Runner,
    settings: dict,
    pack: PackManifest,
    timeout_s: int,
) -> EditRunRecord:
    """Run one edit task and return the record of the run.

    The workspace of the task is always fresh: a stale one is removed first, so
    a run never grades the leftovers of an earlier run. The workspace is seeded
    from the starting part of the task, the model is asked for the edit, and the
    promoted revision is graded against the expectations of the task.

    A task that cannot be seeded, an edit that was not promoted and a task
    whose checks did not pass are all records and never exceptions.
    """
    from aturb.agent.edit import edit_part

    task_out = Path(results_dir) / task.task_id
    workspace = task_out / WORKSPACE_DIR_NAME
    result_file = task_out / RESULT_FILE_NAME
    _fresh(workspace)
    seed_source, error = _seed(task, workspace, runner, pack, timeout_s,
                               settings)
    if error:
        return _record(task, result_file, workspace, error=error,
                       stop_reason=SEED_FAILED)
    try:
        instruction = task.instruction_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return _record(task, result_file, workspace,
                       error=f"the instruction could not be read: {exc}",
                       stop_reason=EDIT_FAILED)
    try:
        edit_res = edit_part(workspace, instruction, client, runner, settings,
                             pack, timeout_s)
    except (OSError, ValueError, RevisionError) as exc:
        return _record(task, result_file, workspace,
                       error=f"the edit could not be run: {exc}",
                       stop_reason=EDIT_FAILED)
    generate = edit_res.generate
    report_text = (format_change_report(edit_res.change_report)
                   if edit_res.change_report is not None else "")
    ratio = _output_ratio(generate, settings)
    if not edit_res.promoted:
        return _record(
            task, result_file, workspace, promoted=False,
            attempts=generate.attempts, input_tokens=generate.input_tokens,
            output_tokens=generate.output_tokens, cost_usd=generate.cost_usd,
            stop_reason=generate.stop_reason,
            error=edit_res.error or "the edit was not promoted",
            failed_checks=(NOT_PROMOTED,), change_report_text=report_text,
            output_tokens_ratio=ratio)
    grade = grade_edit(task, workspace, seed_source=seed_source)
    return _record(
        task, result_file, workspace,
        status="pass" if grade.passed else "fail", passed=grade.passed,
        score=grade.score, max_score=grade.max_score, promoted=True,
        attempts=generate.attempts, input_tokens=generate.input_tokens,
        output_tokens=generate.output_tokens, cost_usd=generate.cost_usd,
        stop_reason=generate.stop_reason,
        failed_checks=tuple(c.name for c in grade.checks if not c.passed),
        drifted_params=grade.drifted_params, change_report_text=report_text,
        output_tokens_ratio=ratio)


def _record(
    task: EditTask,
    result_file: Path,
    workspace: Path,
    *,
    status: str = "error",
    passed: bool = False,
    score: float = 0.0,
    max_score: float = MAX_SCORE,
    promoted: bool = False,
    attempts: int = 0,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    stop_reason: str = "",
    error: str = "",
    failed_checks: tuple[str, ...] = (),
    drifted_params: tuple[str, ...] = (),
    change_report_text: str = "",
    output_tokens_ratio: float = 0.0,
) -> EditRunRecord:
    """Build the record of a run and write it to its own file."""
    record = EditRunRecord(
        task_id=task.task_id, part_id=task.part_id, status=status,
        passed=passed, score=score, max_score=max_score, promoted=promoted,
        attempts=attempts, input_tokens=input_tokens,
        output_tokens=output_tokens, cost_usd=cost_usd, stop_reason=stop_reason,
        error=error, failed_checks=failed_checks,
        drifted_params=drifted_params, change_report_text=change_report_text,
        output_tokens_ratio=output_tokens_ratio,
        source_lines=_source_lines(workspace),
        workspace_dir=workspace, result_file=result_file)
    atomic_write_text(result_file, _toml(record))
    return record


def _output_ratio(generate, settings: dict) -> float:
    """Return the share of the output cap that the final attempt used.

    The ratio is 0.0 when the final attempt produced no tokens or when the
    configured cap is zero or absent, so it never divides by zero.
    """
    final = int(getattr(generate, "final_output_tokens", 0) or 0)
    cap = int(settings.get("max_output_tokens", 0) or 0)
    if final <= 0 or cap <= 0:
        return 0.0
    return final / cap


def _source_lines(workspace: Path) -> int:
    """Return the line count of the source of the active revision, or 0."""
    try:
        revision_dir = active_revision_dir(workspace)
        manifest = read_manifest(revision_dir / MANIFEST_FILE_NAME)
        source = read_part_source(revision_dir, manifest)
    except (OSError, ValueError):
        return 0
    return len(source.splitlines())


def _fresh(workspace: Path) -> None:
    """Remove a stale workspace and make the folder of the run."""
    shutil.rmtree(workspace, ignore_errors=True)
    workspace.parent.mkdir(parents=True, exist_ok=True)


def _seed(
    task: EditTask,
    workspace: Path,
    runner: Runner,
    pack: PackManifest,
    timeout_s: int,
    settings: dict | None = None,
) -> tuple[str, str]:
    """Seed the workspace of the task and return the source and the error."""
    from aturb.agent.seed import seed_workspace

    try:
        seed = seed_workspace(task.seed_part, workspace, task.part_id,
                              runner, pack, timeout_s, settings=settings)
    except (OSError, ValueError) as exc:
        return "", f"the workspace could not be seeded: {exc}"
    if seed.status != "ok":
        return "", seed.error or "the starting part did not build"
    try:
        source = task.seed_part.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return "", f"the starting part could not be read: {exc}"
    return source, ""


def _toml(record: EditRunRecord) -> str:
    """Return the TOML text of the record of one run."""
    lines = [
        f"task_id = {_string(record.task_id)}",
        f"part_id = {_string(record.part_id)}",
        f"status = {_string(record.status)}",
        f"passed = {str(record.passed).lower()}",
        f"score = {float(record.score)!r}",
        f"max_score = {float(record.max_score)!r}",
        f"promoted = {str(record.promoted).lower()}",
        f"attempts = {int(record.attempts)}",
        f"input_tokens = {int(record.input_tokens)}",
        f"output_tokens = {int(record.output_tokens)}",
        f"cost_usd = {float(record.cost_usd)!r}",
        f"stop_reason = {_string(record.stop_reason)}",
        f"error = {_string(record.error)}",
        f"failed_checks = {_string_list(record.failed_checks)}",
        f"drifted_params = {_string_list(record.drifted_params)}",
        f"workspace_dir = {_string(WORKSPACE_DIR_NAME)}",
        f"result_file = {_string(RESULT_FILE_NAME)}",
        f"change_report_text = {_string(record.change_report_text)}",
        f"output_tokens_ratio = {float(record.output_tokens_ratio)!r}",
        f"source_lines = {int(record.source_lines)}",
    ]
    return "\n".join(lines) + "\n"


def _string(value: str) -> str:
    """Return a TOML basic string for a text."""
    return json.dumps(value, ensure_ascii=False)


def _string_list(values: tuple[str, ...]) -> str:
    """Return a TOML array of strings."""
    return "[" + ", ".join(_string(value) for value in values) + "]"

"""Run one multi-step edit chain of an evaluation set and record what it produced.

The runner seeds a fresh workspace from the starting part of the chain, asks the
model for every step in order, grades every promoted revision against the
expectations of its step and writes a portable record of the run. Every step is
graded against the part that came before it, and a step that was not promoted
stops the chain at once. The agent modules are imported inside the helpers.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from aturb.agent.change_report import format_change_report
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    active_revision_dir,
    read_manifest,
    read_part_source,
)
from aturb.agent.types import ModelClient
from aturb.contract.runner import Runner
from aturb.evals.chain_task import ChainStep, ChainTask
from aturb.evals.edit_task import EditTask
from aturb.packs import PackManifest
from aturb.workspace.io import atomic_write_text

RESULT_FILE_NAME = "chain_result.toml"
WORKSPACE_DIR_NAME = "workspace"
CHAIN_MAX_SCORE = 1.0  # starting default
COMPLETED = "completed"
STEP_FAILED = "step_failed"
NOT_PROMOTED = "edit_not_promoted"
SEED_FAILED = "seed_failed"
EDIT_FAILED = "edit_failed"


@dataclass(frozen=True)
class ChainStepRecord:
    """The record of one step of a chain: a pass, a fail or an error."""

    step_id: str
    status: str
    passed: bool
    score: float
    max_score: float
    promoted: bool
    revision_id: str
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


@dataclass(frozen=True)
class ChainRunRecord:
    """The record of one run of one chain; the score is the mean of the steps."""

    chain_id: str
    part_id: str
    status: str
    passed: bool
    score: float
    max_score: float
    steps_passed: int
    total_steps: int
    first_failed_step: str
    attempts: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    stop_reason: str
    error: str
    steps: tuple[ChainStepRecord, ...]
    workspace_dir: Path
    result_file: Path


def run_chain_task(
    chain: ChainTask,
    results_dir: Path,
    client: ModelClient,
    runner: Runner,
    settings: dict,
    pack: PackManifest,
    timeout_s: int,
    *,
    stop_on_fail: bool = True,
) -> ChainRunRecord:
    """Run one chain and return the record of the run.

    The workspace of the chain is always fresh and is seeded once from the
    starting part of the chain; every step is then edited and graded in order,
    on that one workspace. Every expectation file is read before the workspace
    is seeded, so a chain with a broken expectation never calls the model.
    """
    from aturb.agent.seed import seed_workspace
    from aturb.evals.edit_grade import load_expected_edit

    chain_out = Path(results_dir) / chain.chain_id
    workspace_dir = chain_out / WORKSPACE_DIR_NAME
    result_file = chain_out / RESULT_FILE_NAME
    shutil.rmtree(workspace_dir, ignore_errors=True)
    workspace_dir.parent.mkdir(parents=True, exist_ok=True)
    for step in chain.steps:
        load_expected_edit(step.expected_file)
    try:
        seed = seed_workspace(chain.seed_part, workspace_dir, chain.part_id,
                              runner, pack, timeout_s, settings=settings)
    except (OSError, ValueError) as exc:
        return _record(chain, result_file, workspace_dir, steps=(),
                       status="error", stop_reason=SEED_FAILED,
                       error=f"the workspace could not be seeded: {exc}")
    if seed.status != "ok":
        return _record(chain, result_file, workspace_dir, steps=(),
                       status="error",
                       stop_reason=seed.stop_reason or SEED_FAILED,
                       error=seed.error or "the starting part did not build")
    step_records: list[ChainStepRecord] = []
    for step in chain.steps:
        record = _run_step(chain, step, workspace_dir, client, runner,
                           settings, pack, timeout_s)
        step_records.append(record)
        if not record.promoted or (stop_on_fail and not record.passed):
            break
    return _record(chain, result_file, workspace_dir, steps=tuple(step_records))


def _run_step(chain: ChainTask, step: ChainStep, workspace_dir: Path,
              client: ModelClient, runner: Runner, settings: dict,
              pack: PackManifest, timeout_s: int) -> ChainStepRecord:
    """Run one step of a chain and return the record of the step."""
    from aturb.agent.edit import edit_part
    from aturb.evals.edit_grade import grade_edit

    pre_step_source = _active_source(workspace_dir)
    try:
        instruction = step.instruction_file.read_text(encoding="utf-8")
        edit_res = edit_part(workspace_dir, instruction, client, runner,
                             settings, pack, timeout_s)
    except (OSError, ValueError) as exc:
        return _step_error(step, f"the step could not be run: {exc}")
    generate = edit_res.generate
    report_text = (format_change_report(edit_res.change_report)
                   if edit_res.change_report is not None else "")
    error = edit_res.error or generate.error
    common: dict[str, Any] = dict(
        step_id=step.step_id, revision_id=edit_res.revision_id,
        attempts=generate.attempts, input_tokens=generate.input_tokens,
        output_tokens=generate.output_tokens, cost_usd=generate.cost_usd,
        change_report_text=report_text,
        output_tokens_ratio=_output_ratio(generate, settings),
        source_lines=len(_active_source(workspace_dir).splitlines()))
    if not edit_res.promoted:
        return ChainStepRecord(
            status="error", passed=False, score=0.0, max_score=CHAIN_MAX_SCORE,
            promoted=False, stop_reason=generate.stop_reason or NOT_PROMOTED,
            error=error or "the edit was not promoted",
            failed_checks=(NOT_PROMOTED,), drifted_params=(), **common)
    task = EditTask(
        task_id=step.step_id, part_id=chain.part_id, name=chain.name,
        description=chain.description, seed_part=chain.seed_part,
        instruction_file=step.instruction_file, task_dir=step.step_dir)
    grade = grade_edit(task, workspace_dir, expected_path=step.expected_file,
                       seed_source=pre_step_source)
    return ChainStepRecord(
        status="pass" if grade.passed else "fail", passed=grade.passed,
        score=grade.score, max_score=grade.max_score, promoted=True,
        stop_reason=generate.stop_reason, error=error,
        failed_checks=tuple(c.name for c in grade.checks if not c.passed),
        drifted_params=grade.drifted_params, **common)


def _step_error(step: ChainStep, error: str) -> ChainStepRecord:
    """Return the record of a step that never reached the model."""
    return ChainStepRecord(
        step_id=step.step_id, status="error", passed=False, score=0.0,
        max_score=CHAIN_MAX_SCORE, promoted=False, revision_id="", attempts=0,
        input_tokens=0, output_tokens=0, cost_usd=0.0, stop_reason=EDIT_FAILED,
        error=error, failed_checks=(EDIT_FAILED,), drifted_params=(),
        change_report_text="", output_tokens_ratio=0.0, source_lines=0)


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


def _active_source(workspace_dir: Path) -> str:
    """Return the source of the active revision of the workspace."""
    try:
        revision_dir = active_revision_dir(workspace_dir)
        manifest = read_manifest(revision_dir / MANIFEST_FILE_NAME)
        return read_part_source(revision_dir, manifest)
    except (OSError, ValueError):
        return ""


def _record(chain: ChainTask, result_file: Path, workspace_dir: Path,
            steps: tuple[ChainStepRecord, ...], *, status: str = "",
            stop_reason: str = "", error: str = "") -> ChainRunRecord:
    """Build the record of a run of a chain and write it to its own file."""
    total = len(chain.steps)
    steps_passed = sum(1 for step in steps if step.passed)
    passed = bool(total) and steps_passed == total
    score = sum(step.score for step in steps) / total if total else 0.0
    first_failed = next((s.step_id for s in steps if not s.passed), "")
    if not status:
        status = "pass" if passed else (
            "error" if any(s.status == "error" for s in steps) else "fail")
    if not stop_reason:
        stop_reason = COMPLETED if passed else next(
            (s.stop_reason or NOT_PROMOTED for s in steps if not s.promoted),
            STEP_FAILED)
    if not error:
        error = next((s.error for s in steps if not s.passed), "")
    record = ChainRunRecord(
        chain_id=chain.chain_id, part_id=chain.part_id, status=status,
        passed=passed, score=score, max_score=CHAIN_MAX_SCORE,
        steps_passed=steps_passed, total_steps=total,
        first_failed_step=first_failed,
        attempts=sum(s.attempts for s in steps),
        input_tokens=sum(s.input_tokens for s in steps),
        output_tokens=sum(s.output_tokens for s in steps),
        cost_usd=sum(s.cost_usd for s in steps),
        stop_reason=stop_reason, error=error, steps=steps,
        workspace_dir=workspace_dir, result_file=result_file)
    atomic_write_text(result_file, _toml(record))
    return record


def _toml(record: ChainRunRecord) -> str:
    """Return the TOML text of the record of one run of a chain."""
    values = asdict(record)
    steps = values.pop("steps")
    values.update(workspace_dir=WORKSPACE_DIR_NAME,
                  result_file=RESULT_FILE_NAME)
    lines = _fields(values)
    for step in steps:
        lines += ["", "[[steps]]"] + _fields(step)
    return "\n".join(lines) + "\n"


def _fields(values: dict) -> list[str]:
    """Return the TOML lines of the fields of a record."""
    lines = []
    for key, value in values.items():
        if isinstance(value, bool):
            text = str(value).lower()
        elif isinstance(value, (int, float)):
            text = repr(value)
        elif isinstance(value, (tuple, list)):
            text = "[" + ", ".join(json.dumps(str(item), ensure_ascii=False)
                                   for item in value) + "]"
        else:
            text = json.dumps(str(value), ensure_ascii=False)
        lines.append(f"{key} = {text}")
    return lines

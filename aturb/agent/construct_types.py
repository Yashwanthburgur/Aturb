"""Construction result records and their deterministic TOML serialization."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from aturb.agent.construct_plan import (
    FACES_KEY_PREFIX,
    MEASURABLE_KEYS,
    OPS,
    ConstructionPlan,
    StepExpectation,
    is_measurable_key,
)  # noqa: F401

__all__ = [
    "ConstructionPlan",
    "FACES_KEY_PREFIX",
    "MEASURABLE_KEYS",
    "OPS",
    "StepExpectation",
    "is_measurable_key",
]

from aturb.agent.record import toml_string
from aturb.agent.revisions import MANIFEST_FILE_NAME, active_revision_dir
from aturb.workspace.io import atomic_write_text


@dataclass(frozen=True)
class ConstructStepRecord:
    step_id: str
    title: str
    status: str
    revision_id: str
    attempts: int
    input_tokens: int
    output_tokens: int
    final_output_tokens: int
    output_tokens_ratio: float
    source_lines: int
    cost_usd: float
    stop_reason: str
    error: str = ""
    critic: dict | None = None
    step_checks: tuple[dict, ...] = ()


@dataclass(frozen=True)
class ConstructResult:
    part_id: str
    status: str
    passed: bool
    steps_completed: int
    total_steps: int
    failed_step: str
    active_revision: str
    stop_reason: str
    error: str
    plan: ConstructionPlan | None
    steps: tuple[ConstructStepRecord, ...]
    input_tokens: int
    output_tokens: int
    cost_usd: float
    workspace_dir: Path
    result_file: Path


def _sync_workspace(workspace: Path) -> None:
    """Mirror the active verified revision at the workspace root for scoring."""
    try:
        revision = active_revision_dir(workspace)
    except Exception:
        return
    shutil.copy2(revision / MANIFEST_FILE_NAME, workspace / MANIFEST_FILE_NAME)
    for name in ("project", "renders"):
        source = revision / name
        target = workspace / name
        shutil.rmtree(target, ignore_errors=True)
        if source.is_dir():
            shutil.copytree(source, target)


def _critic_lines(critic: dict) -> list[str]:
    findings = []
    for finding in critic.get("findings", []):
        fields = ", ".join(
            f"{key} = {toml_string(str(finding.get(key, '')))}"
            for key in ("severity", "view", "feature", "observation", "suggested_fix"))
        findings.append("{" + fields + "}")
    return [
        f"critic_status = {toml_string(str(critic.get('status', '')))}",
        f"critic_findings = [{', '.join(findings)}]",
        f"critic_summary = {toml_string(str(critic.get('summary', '')))}",
        f"critic_error = {toml_string(str(critic.get('error', '')))}",
        f"critic_repairs = {int(critic.get('repairs', 0))}",
        f"critic_warning = {toml_string(str(critic.get('warning', '')))}",
    ]


def finish_construct_result(
        part_id: str, workspace: Path, status: str, passed: bool,
        completed: int, total: int, failed: str, active: str, reason: str,
        error: str, plan: ConstructionPlan | None,
        records: list[ConstructStepRecord] | tuple[ConstructStepRecord, ...],
        totals: list) -> ConstructResult:
    """Sync the active revision and write the construction result atomically."""
    _sync_workspace(workspace)
    result = ConstructResult(
        part_id, status, passed, completed, total, failed, active, reason, error,
        plan, tuple(records), totals[0], totals[1], totals[2], workspace,
        workspace / "construct_result.toml")
    lines = [f"part_id = {toml_string(part_id)}", f"status = {toml_string(status)}",
             f"passed = {str(passed).lower()}", f"steps_completed = {completed}",
             f"total_steps = {total}", f"failed_step = {toml_string(failed)}",
             f"active_revision = {toml_string(active)}",
             f"stop_reason = {toml_string(reason)}", f"error = {toml_string(error)}",
             f"input_tokens = {totals[0]}", f"output_tokens = {totals[1]}",
             f"cost_usd = {totals[2]!r}"]
    for record in records:
        lines.extend(["", "[[steps]]"])
        for key, value in record.__dict__.items():
            if key == "critic":
                if value is not None:
                    lines.extend(_critic_lines(value))
                continue
            if isinstance(value, bool):
                text = str(value).lower()
            elif isinstance(value, (int, float)):
                text = repr(value)
            elif isinstance(value, (dict, list, tuple)):
                text = toml_string(json.dumps(value))
            else:
                text = toml_string(str(value))
            lines.append(f"{key} = {text}")
    atomic_write_text(result.result_file, "\n".join(lines) + "\n")
    return result

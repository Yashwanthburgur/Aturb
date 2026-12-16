"""Incremental construction through the existing generate and edit contracts."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from aturb.agent.construct_plan import (
    MAX_PLAN_STEPS,
    ConstructionPlan,
    ConstructionStep,
    plan_construction,
    save_plan,
)
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.record import toml_string
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    active_revision_dir,
    ensure_history,
    load_history,
    read_manifest,
    read_part_source,
)
from aturb.agent.trace import TraceRecorder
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


def construct_part(requirement: str, part_id: str, workspace_dir: Path, client,
                   runner, settings: dict, pack, *,
                   plan: ConstructionPlan | None = None, plan_only: bool = False,
                   timeout_s: int = 60, render_views: bool = True,
                   max_steps: int = MAX_PLAN_STEPS,
                   trace: TraceRecorder | None = None) -> ConstructResult:
    """Plan and build one part, stopping at the first unverified step."""
    workspace = Path(workspace_dir)
    if (workspace / "history.toml").exists():
        raise ValueError(
            "the workspace already holds a history; construct into a fresh directory")
    workspace.mkdir(parents=True, exist_ok=True)
    recorder = trace or TraceRecorder(workspace)
    with recorder.run("Construct " + part_id, {"requirement": requirement}) as scope:
        result = _construct_part(
            requirement, part_id, workspace, client, runner, settings, pack,
            plan=plan, plan_only=plan_only, timeout_s=timeout_s,
            render_views=render_views, max_steps=max_steps, trace=recorder)
        scope["status"] = "ok" if result.passed else "error"
        scope["title"] = f"Construction {result.status}"
        scope["payload"] = {"steps_completed": result.steps_completed,
                            "total_steps": result.total_steps,
                            "stop_reason": result.stop_reason, "error": result.error}
        return result


def _construct_part(requirement: str, part_id: str, workspace: Path, client,
                    runner, settings: dict, pack, *,
                    plan: ConstructionPlan | None = None, plan_only: bool = False,
                    timeout_s: int = 60, render_views: bool = True,
                    max_steps: int = MAX_PLAN_STEPS, trace) -> ConstructResult:
    settings = dict(settings)
    settings["render_views"] = render_views
    totals = [0, 0, 0.0]
    if plan is None:
        planned = plan_construction(requirement, part_id, client, settings,
                                    max_steps=max_steps, trace=trace)
        _add(totals, planned.input_tokens,
             planned.output_tokens, planned.cost_usd)
        if not planned.ok:
            return _finish(part_id, workspace, "error", False, 0, 0, "", "",
                           planned.stop_reason, planned.error, None, (), totals)
        plan = planned.plan
    else:
        trace.record("plan", "plan_start", "Using supplied plan", "running")
        trace.record("plan", "plan_done", f"Plan ready · {len(plan.steps)} steps",
                     payload={"summary": plan.summary,
                              "steps": [{"step_id": step.step_id, "title": step.title,
                                         "instruction": step.instruction,
                                         "verify_focus": step.verify_focus}
                                        for step in plan.steps]})
    save_plan(plan, workspace / "plan.toml")
    if plan_only:
        return _finish(part_id, workspace, "planned", True, 0, len(plan.steps),
                       "", "", "plan_only", "", plan, (), totals)

    records: list[ConstructStepRecord] = []
    completed = 0
    first = plan.steps[0]
    trace.record("construct", "step_start", f"Step 1/{len(plan.steps)} · {first.title}",
                 "running", step_index=1, payload={"step_id": first.step_id})
    generated = generate_part(
        _step_one_requirement(plan), workspace, client, runner,
        settings, pack, timeout_s, part_id=part_id, trace=trace, step_index=1)
    write_generate_manifest(generated)
    _trace_check(trace, plan, 0, generated)
    _add(totals, generated.input_tokens,
         generated.output_tokens, generated.cost_usd)
    if generated.status != "ok":
        records.append(_record(first, generated, settings, workspace))
        return _finish(part_id, workspace, "error", False, completed,
                       len(plan.steps), first.step_id, _active(workspace),
                       generated.stop_reason, generated.error, plan, records, totals)
    history = ensure_history(workspace)
    completed = 1
    records.append(_record(first, generated, settings, workspace,
                           revision_id=history.active_revision))

    for index, step in enumerate(plan.steps[1:], start=1):
        trace.record("construct", "step_start",
                     f"Step {index + 1}/{len(plan.steps)} · {step.title}",
                     "running", step_index=index + 1, payload={"step_id": step.step_id})
        try:
            edited = edit_part(
                workspace, _step_edit_instruction(plan, index), client,
                runner, settings, pack, timeout_s, require_approval=False,
                trace=trace, step_index=index + 1)
        except Exception as exc:
            trace.record("construct", "error", f"{step.step_id} failed", "error",
                         step_index=index + 1, payload={"error_summary": str(exc)})
            records.append(ConstructStepRecord(
                step.step_id, step.title, "error", "", 0, 0, 0, 0, 0.0,
                _source_lines(workspace), 0.0, "edit_error", str(exc)))
            return _finish(part_id, workspace, "error", False, completed,
                           len(plan.steps), step.step_id, _active(workspace),
                           "edit_error", str(exc), plan, records, totals)
        generated = edited.generate
        _trace_check(trace, plan, index, generated)
        _add(totals, generated.input_tokens, generated.output_tokens,
             generated.cost_usd)
        records.append(_record(step, generated, settings, workspace,
                               revision_id=edited.revision_id,
                               status=edited.status, error=edited.error))
        if not edited.promoted:
            return _finish(part_id, workspace, "error", False, completed,
                           len(plan.steps), step.step_id, edited.active_revision,
                           generated.stop_reason, edited.error or generated.error,
                           plan, records, totals)
        completed += 1
    return _finish(part_id, workspace, "ok", True, completed, len(plan.steps),
                   "", _active(workspace), "built", "", plan, records, totals)


def _trace_check(trace, plan: ConstructionPlan, index: int, generated) -> None:
    step = plan.steps[index]
    geometry = generated.geometry
    valid = bool(
        geometry is not None and geometry.is_valid and geometry.is_single_solid)
    checks = [{"expectation": "valid single solid", "passed": valid,
               "actual": generated.build_status or generated.status}]
    if step.verify_focus:
        checks.append({"expectation": step.verify_focus,
                       "passed": generated.status == "ok",
                       "actual": generated.stop_reason or generated.status})
    trace.record("construct", "step_check", f"{step.step_id} expectations",
                 "ok" if all(check["passed"] for check in checks) else "error",
                 step_index=index + 1, payload={"checks": checks})


def _step_one_requirement(plan: ConstructionPlan) -> str:
    first = plan.steps[0]
    deferred = "; ".join(
        f"{step.step_id}: {step.title}" for step in plan.steps[1:]) or "none"
    return (f"Build ONLY {first.step_id} now as one valid single solid.\n"
            f"Current step: {first.title}\n{first.instruction}\n"
            f"Verify focus: {first.verify_focus}\n\n"
            f"Deferred steps (titles only): {deferred}. "
            f"Do NOT model deferred steps now; build ONLY Step 1 as a clean "
            f"parametric valid single solid with a clear PARAMS block.")


def _step_edit_instruction(plan: ConstructionPlan, index: int) -> str:
    step = plan.steps[index]
    completed = "; ".join(
        f"{item.step_id}: {item.title}" for item in plan.steps[:index]) or "none"
    remaining = "; ".join(
        f"{item.step_id}: {item.title}"
        for item in plan.steps[index + 1:]) or "none"
    return (f"Apply ONLY {step.step_id}: {step.title}\n{step.instruction}\n"
            f"Verify focus: {step.verify_focus}\n"
            f"Preserve all previously verified geometry and unrelated PARAMS. "
            f"Completed: {completed}. "
            f"Deferred (do NOT add them yet): {remaining}.")


def _record(step: ConstructionStep, generated, settings: dict, workspace: Path,
            *, revision_id: str = "", status: str = "", error: str = ""):
    cap = int(settings.get("max_output_tokens", 0) or 0)
    final = int(generated.final_output_tokens or 0)
    return ConstructStepRecord(
        step.step_id, step.title, status or generated.status, revision_id,
        generated.attempts, generated.input_tokens, generated.output_tokens,
        final, final / cap if cap else 0.0, _source_lines(workspace),
        generated.cost_usd, generated.stop_reason, error or generated.error)


def _source_lines(workspace: Path) -> int:
    try:
        revision = active_revision_dir(workspace)
        manifest = read_manifest(revision / MANIFEST_FILE_NAME)
        return len(read_part_source(revision, manifest).splitlines())
    except Exception:
        return 0


def _active(workspace: Path) -> str:
    try:
        return load_history(workspace).active_revision
    except Exception:
        return ""


def _add(totals: list, input_tokens: int, output_tokens: int, cost: float) -> None:
    totals[0] += input_tokens
    totals[1] += output_tokens
    totals[2] += cost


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


def _finish(part_id: str, workspace: Path, status: str, passed: bool,
            completed: int, total: int, failed: str, active: str, reason: str,
            error: str, plan: ConstructionPlan | None,
            records: list[ConstructStepRecord], totals: list) -> ConstructResult:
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
            if isinstance(value, bool):
                text = str(value).lower()
            elif isinstance(value, (int, float)):
                text = repr(value)
            else:
                text = toml_string(str(value))
            lines.append(f"{key} = {text}")
    atomic_write_text(result.result_file, "\n".join(lines) + "\n")
    return result

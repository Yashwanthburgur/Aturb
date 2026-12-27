"""Incremental construction through the existing generate and edit contracts."""

from __future__ import annotations

from pathlib import Path

from aturb.agent.construct_critic import evaluate_step_critic
from aturb.agent.construct_plan import (
    MAX_PLAN_STEPS,
    ConstructionPlan,
    ConstructionStep,
    plan_construction,
    save_plan,
)
from aturb.agent.construct_types import ConstructResult, ConstructStepRecord
from aturb.agent.construct_types import _sync_workspace as sync_workspace
from aturb.agent.construct_types import finish_construct_result as _finish
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    active_revision_dir,
    ensure_history,
    load_history,
    read_manifest,
    read_part_source,
    rollback_revision,
)
from aturb.agent.step_checks import (
    StepCheck,
    StepSnapshot,
    format_expectation,
    measure_expectation,
    snapshot_from_generate,
)
from aturb.agent.trace import TraceRecorder


def construct_part(requirement: str, part_id: str, workspace_dir: Path, client,
                   runner, settings: dict, pack, *,
                   plan: ConstructionPlan | None = None, plan_only: bool = False,
                   timeout_s: int = 60, render_views: bool = True,
                   max_steps: int = MAX_PLAN_STEPS, critic_client=None,
                   critic_settings: dict | None = None,
                   fail_on_expectation: bool = False,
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
            render_views=render_views, max_steps=max_steps,
            critic_client=critic_client, critic_settings=critic_settings,
            fail_on_expectation=fail_on_expectation, trace=recorder)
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
                    max_steps: int = MAX_PLAN_STEPS, critic_client=None,
                    critic_settings: dict | None = None,
                    fail_on_expectation: bool = False, trace) -> ConstructResult:
    settings = dict(settings)
    critic_options = dict(critic_settings or {})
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
    assert plan is not None
    save_plan(plan, workspace / "plan.toml")
    if plan_only:
        return _finish(part_id, workspace, "planned", True, 0, len(plan.steps),
                       "", "", "plan_only", "", plan, (), totals)

    records: list[ConstructStepRecord] = []
    completed = 0
    prev_snapshot: StepSnapshot | None = None
    first = plan.steps[0]
    trace.record("construct", "step_start", f"Step 1/{len(plan.steps)} · {first.title}",
                 "running", step_index=1, payload={"step_id": first.step_id})
    generated = generate_part(
        _step_one_requirement(plan), workspace, client, runner,
        settings, pack, timeout_s, part_id=part_id, trace=trace, step_index=1)
    write_generate_manifest(generated)
    after_snapshot = snapshot_from_generate(generated)
    step1_checks = _trace_check(
        trace, plan, 0, generated, before=None, after=after_snapshot,
        fail_on_expectation=fail_on_expectation)
    _add(totals, generated.input_tokens,
         generated.output_tokens, generated.cost_usd)
    if generated.status != "ok":
        records.append(_record(first, generated, settings, workspace,
                               step_checks=step1_checks))
        return _finish(part_id, workspace, "error", False, completed,
                       len(plan.steps), first.step_id, _active(workspace),
                       generated.stop_reason, generated.error, plan, records, totals)
    failed_exps = _failed_expectations(step1_checks)
    if fail_on_expectation and failed_exps:
        err = _expectation_error(first.step_id, failed_exps)
        records.append(_record(
            first, generated, settings, workspace,
            status="error", error=err, stop_reason="expectation_failed",
            step_checks=step1_checks))
        return _finish(part_id, workspace, "error", False, completed,
                       len(plan.steps), first.step_id, _active(workspace),
                       "expectation_failed", err, plan, records, totals)
    history = ensure_history(workspace)
    completed = 1
    outcome = evaluate_step_critic(
        requirement, first, workspace, generated, client=client,
        critic_client=critic_client, runner=runner, settings=settings, pack=pack,
        timeout_s=timeout_s, options=critic_options, totals=totals, trace=trace,
        step_index=1)
    records.append(_record(
        first, outcome.generated or generated, settings, workspace,
        revision_id=outcome.revision_id or history.active_revision,
        critic=outcome.record, step_checks=step1_checks))
    prev_snapshot = snapshot_from_generate(
        outcome.generated or generated) or after_snapshot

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
        after_snapshot = snapshot_from_generate(generated)
        step_checks = _trace_check(
            trace, plan, index, generated,
            before=prev_snapshot, after=after_snapshot,
            fail_on_expectation=fail_on_expectation)
        _add(totals, generated.input_tokens, generated.output_tokens,
             generated.cost_usd)
        records.append(_record(step, generated, settings, workspace,
                               revision_id=edited.revision_id,
                               status=edited.status, error=edited.error,
                               step_checks=step_checks))
        if not edited.promoted:
            return _finish(part_id, workspace, "error", False, completed,
                           len(plan.steps), step.step_id, edited.active_revision,
                           generated.stop_reason, edited.error or generated.error,
                           plan, records, totals)
        failed_exps = _failed_expectations(step_checks)
        if fail_on_expectation and failed_exps:
            err = _expectation_error(step.step_id, failed_exps)
            if edited.parent_revision:
                rollback_revision(workspace, edited.parent_revision)
            records[-1] = _record(
                step, generated, settings, workspace,
                revision_id=edited.revision_id, status="error", error=err,
                stop_reason="expectation_failed", step_checks=step_checks)
            return _finish(part_id, workspace, "error", False, completed,
                           len(plan.steps), step.step_id, _active(workspace),
                           "expectation_failed", err, plan, records, totals)
        outcome = evaluate_step_critic(
            requirement, step, workspace, generated, client=client,
            critic_client=critic_client, runner=runner, settings=settings, pack=pack,
            timeout_s=timeout_s, options=critic_options, totals=totals, trace=trace,
            step_index=index + 1)
        records[-1] = _record(
            step, outcome.generated or generated, settings, workspace,
            revision_id=outcome.revision_id or edited.revision_id,
            status=edited.status, error=edited.error, critic=outcome.record,
            step_checks=step_checks)
        prev_snapshot = snapshot_from_generate(
            outcome.generated or generated) or after_snapshot
        completed += 1
    return _finish(part_id, workspace, "ok", True, completed, len(plan.steps),
                   "", _active(workspace), "built", "", plan, records, totals)


def _failed_expectations(step_checks: tuple[dict, ...]) -> list[dict]:
    return [check for check in step_checks if check.get("passed") is False]


def _expectation_error(step_id: str, failed: list[dict]) -> str:
    details = "; ".join(
        f"{c['expectation']} (actual {c['actual']})" for c in failed
    )
    return f"{step_id} failed measured expectation(s): {details}"


def _trace_check(
    trace,
    plan: ConstructionPlan,
    index: int,
    generated,
    *,
    before: StepSnapshot | None = None,
    after: StepSnapshot | None = None,
    fail_on_expectation: bool = False,
) -> tuple[dict, ...]:
    step = plan.steps[index]
    geometry = generated.geometry
    valid = bool(
        geometry is not None and geometry.is_valid and geometry.is_single_solid)
    checks: list[dict] = [{
        "expectation": "valid single solid",
        "key": "single_solid",
        "op": "=",
        "expected": 1.0,
        "measured_before": None,
        "measured_after": 1.0 if valid else 0.0,
        "passed": valid,
        "measured": True,
        "actual": generated.build_status or generated.status,
        "note": "",
    }]
    measured_records: list[dict] = []
    any_failed = False
    for exp in step.expect:
        chk: StepCheck = measure_expectation(exp, before, after)
        entry = {
            **chk.to_dict(),
            "expectation": format_expectation(exp),
            "measured": chk.passed is not None,
            "actual": (
                "not measured" if chk.measured_after is None
                else f"{chk.measured_after:g}"
            ),
        }
        checks.append(entry)
        measured_records.append(entry)
        if chk.passed is False:
            any_failed = True
    payload: dict = {"checks": checks}
    if step.verify_focus:
        payload["intent"] = step.verify_focus
        payload["intent_measured"] = False
    status = "error" if (not valid or (fail_on_expectation and any_failed)) else (
        "warn" if any_failed else "ok")
    trace.record(
        "construct", "step_check", f"{step.step_id} expectations",
        status, step_index=index + 1, payload=payload,
    )
    return tuple(measured_records)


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
            *, revision_id: str = "", status: str = "", error: str = "",
            critic: dict | None = None,
            step_checks: tuple[dict, ...] = (),
            stop_reason: str = ""):
    cap = int(settings.get("max_output_tokens", 0) or 0)
    final = int(generated.final_output_tokens or 0)
    return ConstructStepRecord(
        step.step_id, step.title, status or generated.status, revision_id,
        generated.attempts, generated.input_tokens, generated.output_tokens,
        final, final / cap if cap else 0.0, _source_lines(workspace),
        generated.cost_usd, stop_reason or generated.stop_reason,
        error or generated.error, critic, step_checks)


def _source_lines(workspace: Path) -> int:
    try:
        revision = active_revision_dir(workspace)
        manifest = read_manifest(revision / MANIFEST_FILE_NAME)
        return len(read_part_source(revision, manifest).splitlines())
    except Exception:
        return 0


def _sync_workspace(workspace: Path) -> None:
    """Preserve the original private forwarding seam for existing callers."""
    sync_workspace(workspace)


def _active(workspace: Path) -> str:
    try:
        return load_history(workspace).active_revision
    except Exception:
        return ""


def _add(totals: list, input_tokens: int, output_tokens: int, cost: float) -> None:
    totals[0] += input_tokens
    totals[1] += output_tokens
    totals[2] += cost

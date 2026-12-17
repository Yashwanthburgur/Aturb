"""Bounded visual review and one-repair orchestration for verified steps."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aturb.agent.critic import (
    CriticFinding,
    CriticResult,
    compose_critic_prompt,
    critique_renders,
)
from aturb.agent.edit import edit_part
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    active_revision_dir,
    load_history,
    read_manifest,
    rollback_revision,
)
from aturb.agent.run import compute_cost_usd, estimate_input_tokens
from aturb.workspace.paths import resolve_inside


@dataclass(frozen=True)
class StepCriticOutcome:
    record: dict | None = None
    generated: object | None = None
    revision_id: str = ""


def resolve_step_sheet(workspace_dir: Path) -> Path | None:
    """Return the active revision's contact sheet, or None when unavailable."""
    try:
        revision = active_revision_dir(Path(workspace_dir))
        manifest = read_manifest(revision / MANIFEST_FILE_NAME)
        renders = manifest.get("renders", {})
        relative = renders.get("sheet") if isinstance(renders, dict) else None
        if not isinstance(relative, str) or not relative.strip():
            return None
        sheet = resolve_inside(revision, relative)
        return sheet if sheet.is_file() else None
    except Exception:
        return None


def format_measured_summary(report, single_solid: bool) -> str:
    """Format neutral measured facts without expectations or a verdict."""
    if report is None:
        return f"single solid: {str(single_solid).lower()}"
    size = getattr(report, "bbox_size", ())
    bbox = " x ".join(f"{float(value):.3f}" for value in size)
    holes = tuple(getattr(report, "holes", ()) or ())
    diameters = ", ".join(
        f"{float(hole.diameter):.3f}" for hole in holes) or "none"
    return (f"bbox: {bbox or 'unavailable'} mm\n"
            f"volume: {float(getattr(report, 'volume', 0.0)):.3f} mm^3\n"
            f"holes: {len(holes)}; diameters: {diameters} mm\n"
            f"single solid: {str(single_solid).lower()}")


def _critic_record(result: CriticResult, repairs: int = 0, warning: str = "") -> dict:
    return {"status": result.status, "summary": result.summary,
            "findings": [finding.to_dict() for finding in result.findings],
            "error": result.error, "repairs": repairs, "warning": warning}


def _budget_allows(requirement: str, step, settings: dict, construction: dict,
                   options: dict, totals: list) -> bool:
    prompt = compose_critic_prompt(requirement, step.title, step.instruction)
    estimated_in = estimate_input_tokens(prompt) + int(
        settings.get("image_token_estimate", 1500))
    estimated_out = int(settings.get("max_output_tokens", 8000))
    estimated_cost = compute_cost_usd(
        estimated_in, estimated_out, float(
            settings.get("input_price_per_mtok", 0.0)),
        float(settings.get("output_price_per_mtok", 0.0)))
    factor = float(options.get("construction_budget_factor", 1.0))
    estimates = (estimated_in, estimated_out, estimated_cost)
    keys = ("max_total_input_tokens",
            "max_total_output_tokens", "max_total_cost_usd")
    return all(totals[index] + estimates[index] <=
               float(construction.get(key, 0)) * factor
               for index, key in enumerate(keys))


def run_step_critic(requirement: str, step, workspace_dir: Path, report, *,
                    client, settings: dict, construction: dict, options: dict,
                    totals: list, trace=None,
                    step_index: int | None = None) -> CriticResult | None:
    """Review one verified step when a sheet and shared budget are available."""
    sheet = resolve_step_sheet(workspace_dir)
    if sheet is None:
        return None
    if not _budget_allows(requirement, step, settings, construction, options, totals):
        if trace is not None:
            trace.record("critic", "critic_done", "Critic skipped: construction budget",
                         "warn", step_index=step_index,
                         payload={"findings": 0, "high_severity": 0,
                                  "error": "construction budget would be exceeded"})
        return None
    measured = format_measured_summary(
        report, bool(report is not None and getattr(report, "is_single_solid", False)))
    result = critique_renders(
        requirement, sheet, step_title=step.title, step_description=step.instruction,
        measured_summary=measured, client=client, settings=settings, trace=trace)
    totals[0] += result.input_tokens
    totals[1] += result.output_tokens
    totals[2] += result.cost_usd
    if result.status == "error" and trace is not None:
        trace.record("critic", "critic_warning", "Critic error; verified step preserved",
                     "warn", step_index=step_index, payload={"error": result.error})
    return result


def format_critic_repair_feedback(
        step_title: str, findings: tuple[CriticFinding, ...]) -> str:
    """Format only high-severity findings as geometric edit instructions."""
    high = tuple(finding for finding in findings if finding.severity == "high")
    if not high:
        return ""
    lines = [
        f"Reapply {step_title} and correct these geometric discrepancies:"]
    for finding in high:
        lines.extend([f"- {finding.feature}: {finding.observation}",
                      f"  Required correction: {finding.suggested_fix}"])
    lines.append("Preserve every unrelated verified feature and dimension.")
    lines.append(
        "Preserve the part's parametric structure and native sheet-metal "
        "bend/flange features (if sheet-metal) so flat-pattern unfolding remains intact.")
    return "\n".join(lines)


def evaluate_step_critic(requirement: str, step, workspace: Path, generated, *,
                         client, critic_client, runner, settings: dict, pack,
                         timeout_s: int, options: dict, totals: list, trace,
                         step_index: int) -> StepCriticOutcome:
    """Run an advisory review and at most one numerically verified repair."""
    if critic_client is None or not options.get("enabled", True):
        return StepCriticOutcome()
    result = run_step_critic(
        requirement, step, workspace, generated.geometry, client=critic_client,
        settings=options, construction=settings, options=options, totals=totals,
        trace=trace, step_index=step_index)
    if result is None:
        return StepCriticOutcome()
    record = _critic_record(result, warning=result.error)
    if (not options.get("auto_repair", True) or not result.has_high_severity
            or int(options.get("max_repairs_per_step", 1)) < 1):
        return StepCriticOutcome(record=record)

    history = load_history(workspace)
    valid_rev = history.active_revision
    valid = next(item for item in history.revisions if item.id == valid_rev)
    repair_base = valid.parent or valid_rev
    if repair_base != valid_rev:
        rollback_revision(workspace, repair_base)
    feedback = format_critic_repair_feedback(step.title, result.findings)
    warning = ""
    try:
        repaired = edit_part(workspace, feedback, client, runner, settings, pack,
                             timeout_s, require_approval=False, trace=trace,
                             step_index=step_index)
        totals[0] += repaired.generate.input_tokens
        totals[1] += repaired.generate.output_tokens
        totals[2] += repaired.generate.cost_usd
        if not repaired.promoted:
            raise ValueError(
                repaired.error or repaired.generate.error or "repair failed")
    except Exception as exc:
        rollback_revision(workspace, valid_rev)
        warning = f"critic repair failed; restored {valid_rev}: {exc}"
        record = _critic_record(result, repairs=1, warning=warning)
        trace.record("critic", "critic_repair", "Critic repair failed; valid revision restored",
                     "warn", step_index=step_index,
                     payload={"valid_revision": valid_rev, "warning": warning})
        return StepCriticOutcome(record=record)

    trace.record("critic", "critic_repair", "Critic repair verified", "ok",
                 step_index=step_index, payload={"valid_revision": valid_rev,
                                                 "revision_id": repaired.revision_id})
    followup = run_step_critic(
        requirement, step, workspace, repaired.generate.geometry, client=critic_client,
        settings=options, construction=settings, options=options, totals=totals,
        trace=trace, step_index=step_index)
    if followup is not None:
        record = _critic_record(followup, repairs=1, warning=followup.error)
    else:
        record["repairs"] = 1
    return StepCriticOutcome(record=record, generated=repaired.generate,
                             revision_id=repaired.revision_id)

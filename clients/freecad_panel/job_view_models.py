"""Grounded view models for the ATURB FreeCAD panel.

Pure Python: the standard library only. Every field is grounded in the JSON
the viewer server returns; a step is never labelled as measured unless the
server carried a real measurement structure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

INTENT_UNMEASURED_LABEL = "Intent — not measured"
TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
_MEASURED_DICT_KEYS = ("change_report", "engineering_delta", "engineering")
_MEASURED_STATUSES = {"pass", "passed", "ok", "fail", "failed", "error"}
_PASS_STATUSES = {"pass", "passed", "ok"}


@dataclass(frozen=True)
class JobProgressModel:
    """One job's UI progress state, grounded in its /api/jobs snapshot."""

    job_id: str
    kind: str
    status: str
    stage: str
    can_cancel: bool
    is_terminal: bool
    event_count: int
    step_lines: tuple[str, ...]
    error: str


@dataclass(frozen=True)
class GroundedStepRow:
    """One construct step, labelled only as measured when it is."""

    step_id: str
    title: str
    status: str
    measured: bool
    verification_label: str
    details: tuple[str, ...]


@dataclass(frozen=True)
class DriftAdvisoryRow:
    """One normalized drift advisory of a change report."""

    parameter: str
    category: str
    message: str


def _has_measured_dict(payload: dict) -> bool:
    for key in _MEASURED_DICT_KEYS:
        value = payload.get(key)
        if isinstance(value, dict) and value:
            return True
    return False


def _event_line(event: dict) -> str:
    status = str(event.get("status") or event.get("kind") or "event").strip()
    title = str(event.get("title") or "").strip()
    line = f"[{status}] {title}".strip()
    payload = event.get("payload")
    if isinstance(payload, dict):
        verify_focus = payload.get("verify_focus")
        if isinstance(verify_focus, str) and verify_focus.strip():
            if not _has_measured_dict(payload):
                line += f" ({INTENT_UNMEASURED_LABEL})"
    return line


def build_job_progress_model(snapshot: dict | None) -> JobProgressModel:
    """Map a /api/jobs/<id> JSON snapshot into UI progress state."""
    snap = snapshot if isinstance(snapshot, dict) else {}
    status = str(snap.get("status") or "unknown").strip() or "unknown"
    is_terminal = status in TERMINAL_JOB_STATUSES
    cancel_requested = bool(snap.get("cancel_requested"))
    can_cancel = status in {"queued", "running"} and not cancel_requested
    stage = str(snap.get("stage") or "").strip()
    if not stage:
        stage = ("Cancelling..." if cancel_requested and not is_terminal
                 else status.capitalize())
    events = snap.get("events")
    valid = ([event for event in events if isinstance(event, dict)]
             if isinstance(events, list) else [])
    return JobProgressModel(
        job_id=str(snap.get("job_id") or ""),
        kind=str(snap.get("kind") or ""),
        status=status,
        stage=stage,
        can_cancel=can_cancel,
        is_terminal=is_terminal,
        event_count=len(valid),
        step_lines=tuple(_event_line(event) for event in valid[-12:]),
        error=str(snap.get("error") or ""),
    )


def _check_has_measured_status(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    status = item.get("status", item.get("result"))
    if isinstance(status, bool):
        return True
    if isinstance(status, str) and status.strip().lower() in _MEASURED_STATUSES:
        return True
    return isinstance(item.get("passed"), bool)


def _is_measured(step: dict) -> bool:
    if step.get("measured") is True:
        return True
    for key in _MEASURED_DICT_KEYS:
        value = step.get(key)
        if isinstance(value, dict) and value:
            return True
    checks = step.get("measured_checks")
    if isinstance(checks, (list, tuple)) and checks:
        return all(_check_has_measured_status(item) for item in checks)
    return False


def _measured_passed(step: dict) -> bool:
    checks = step.get("measured_checks")
    if isinstance(checks, (list, tuple)) and checks:
        statuses = []
        for item in checks:
            if not isinstance(item, dict):
                return False
            status = item.get("status", item.get("result"))
            if isinstance(status, bool):
                statuses.append(status)
            elif isinstance(status, str):
                statuses.append(status.strip().lower() in _PASS_STATUSES)
            elif isinstance(item.get("passed"), bool):
                statuses.append(item["passed"])
            else:
                return False
        return all(statuses)
    passed = step.get("measured_passed")
    if isinstance(passed, bool):
        return passed
    return step.get("status") == "ok"


def _measured_details(step: dict) -> list[str]:
    details: list[str] = []
    checks = step.get("measured_checks")
    if isinstance(checks, (list, tuple)):
        for item in checks:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("check")
                           or item.get("label") or "").strip()
                status = str(item.get("status") or item.get(
                    "result") or "").strip()
                if name and status:
                    details.append(f"{name}: {status}")
                elif name:
                    details.append(name)
                elif status:
                    details.append(status)
            elif isinstance(item, str) and item.strip():
                details.append(item.strip())
    report = step.get("change_report")
    fact_changes = step.get("fact_changes") or (
        report.get("fact_changes") if isinstance(report, dict) else None)
    if isinstance(fact_changes, (list, tuple)):
        for item in fact_changes:
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                details.append(f"{item[0]}: {item[1]} -> {item[2]}")
            elif isinstance(item, str) and item.strip():
                details.append(item.strip())
    return details


def _grounded_step_row(step: dict) -> GroundedStepRow:
    measured = _is_measured(step)
    details: list[str] = []
    if measured:
        label = "Measured — passed" if _measured_passed(
            step) else "Measured — failed"
        details.extend(_measured_details(step))
    else:
        label = INTENT_UNMEASURED_LABEL
        verify_focus = str(step.get("verify_focus") or "").strip()
        if verify_focus:
            details.append(f"Focus: {verify_focus}")
    return GroundedStepRow(
        step_id=str(step.get("step_id") or ""),
        title=str(step.get("title") or ""),
        status=str(step.get("status") or ""),
        measured=measured,
        verification_label=label,
        details=tuple(details),
    )


def build_grounded_construct_steps(
        payload: dict | None) -> tuple[GroundedStepRow, ...]:
    """Map /api/construct step entries onto grounded rows."""
    steps = payload.get("steps") if isinstance(payload, dict) else None
    if not isinstance(steps, list):
        return ()
    return tuple(_grounded_step_row(step) for step in steps
                 if isinstance(step, dict))


def extract_drift_advisories(
        change_report: dict | None) -> tuple[DriftAdvisoryRow, ...]:
    """Normalize the drift advisories of a change report into rows."""
    if not isinstance(change_report, dict):
        return ()
    advisories = change_report.get("drift_advisories")
    if not isinstance(advisories, (list, tuple)):
        return ()
    rows = []
    for item in advisories:
        if isinstance(item, dict):
            parameter = str(item.get("parameter") or item.get("name")
                            or item.get("param") or "").strip()
            category = str(item.get("category") or item.get("kind")
                           or item.get("classification") or "").strip()
            message = str(item.get("message") or item.get("reason")
                          or item.get("detail") or "").strip()
            rows.append(DriftAdvisoryRow(
                parameter=parameter,
                category=category or "advisory",
                message=message))
        else:
            rows.append(DriftAdvisoryRow(
                parameter="", category="advisory", message=str(item).strip()))
    return tuple(rows)


def format_workspace_subtitle(part_id: str, active_revision: str, *,
                              has_part: bool, empty: bool = False) -> str:
    """Return the header subtitle of the workspace."""
    if empty or not has_part:
        return "Empty workspace — ready to generate or construct"
    parts = [str(part_id or "").strip(), str(active_revision or "").strip()]
    parts = [part for part in parts if part]
    if not parts:
        return "Connected"
    return " · ".join(parts)

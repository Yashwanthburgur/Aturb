"""Background job runner for the ATURB FreeCAD panel.

Pure Python: the standard library plus ``clients.freecad_panel.*`` only.
No Qt, no FreeCAD, no imports from ``aturb/`` or ``clients/viewer/``.
"""

from __future__ import annotations

import time

from clients.freecad_panel.api_client import AturbApiError
from clients.freecad_panel.job_view_models import (
    build_grounded_construct_steps,
    build_job_progress_model,
    extract_drift_advisories,
)
from clients.freecad_panel.selection_context import (
    attach_selection_context,
    capture_active_selection,
)
from clients.freecad_panel.view_models import (
    ConstructResultCard,
    construct_result_card,
)

DEFAULT_POLL_INTERVAL_S = 0.25  # starting default
DEFAULT_JOB_TIMEOUT_S = 900.0  # starting default


class JobCancelledNotice(Exception):
    """Raised when a job finishes with status == "cancelled"."""


def run_panel_job(client, kind: str, payload: dict, *, on_started=None,
                  on_progress=None,
                  poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
                  timeout_s: float = DEFAULT_JOB_TIMEOUT_S,
                  sleep_fn=time.sleep,
                  monotonic_fn=time.monotonic) -> dict:
    """Start one background job and poll it to a terminal state.

    Returns the final terminal snapshot dict. Raises ``AturbApiError`` when
    the job does not reach a terminal state within ``timeout_s``.
    """
    started = client.start_job(kind, payload)
    job_id = str(started["job_id"])
    if callable(on_started):
        on_started(job_id, started)
    after_seq = 0
    deadline = monotonic_fn() + timeout_s
    while True:
        snapshot = client.get_job(job_id, after=after_seq,
                                  include_prompts=False)
        after_seq = max(after_seq, int(snapshot.get("latest_seq") or 0))
        model = build_job_progress_model(snapshot)
        if callable(on_progress):
            on_progress(model)
        if model.is_terminal:
            return snapshot
        if monotonic_fn() >= deadline:
            raise AturbApiError(0, f"job {job_id} timed out")
        sleep_fn(poll_interval_s)


def cancel_panel_job(client, job_id: str | None,
                     reason: str = "cancelled from FreeCAD panel") -> dict | None:
    """Request the cooperative cancellation of one job, or return None."""
    if client is None or not job_id:
        return None
    return client.cancel_job(job_id, reason)


def prepare_prompt_with_selection(mode: str, prompt_text: str,
                                  features=None) -> tuple[str, int]:
    """Attach measured selection descriptors to an edit/construct prompt.

    Returns the (possibly augmented) prompt text and the number of
    measured features attached. Generate prompts and empty selections are
    returned unchanged.
    """
    if features is None:
        features = capture_active_selection()
    if mode in {"edit", "construct"} and features:
        return attach_selection_context(prompt_text, features), len(features)
    return prompt_text.strip(), 0


def format_grounded_construct_card(payload: dict) -> ConstructResultCard:
    """Build a ConstructResultCard whose step lines show grounded labels.

    The base card keeps its header lines (Steps, Active revision, Failed at,
    Error); the per-step lines are replaced by each step's grounded
    verification_label plus its detail lines, so unmeasured verify_focus
    strings are never labelled as passed or verified.
    """
    base = construct_result_card(payload)
    steps = build_grounded_construct_steps(payload)
    lines = [line for line in base.lines
             if line.startswith(("Steps:", "Active revision:",
                                 "Failed at:", "Error:"))]
    for step in steps:
        lines.append(
            f"{step.step_id} — {step.title}: {step.verification_label}")
        for detail in step.details:
            lines.append(f"  {detail}")
    return ConstructResultCard(title=base.title, lines=tuple(lines),
                               is_error=base.is_error)


def format_drift_warnings(change_report: dict | None) -> tuple[str, ...]:
    """Return compact drift warning strings for display alongside diffs."""
    warnings = []
    for row in extract_drift_advisories(change_report):
        if row.parameter:
            warnings.append(f"[{row.category}] {row.parameter}: {row.message}")
        else:
            warnings.append(f"[{row.category}] {row.message}")
    return tuple(warnings)

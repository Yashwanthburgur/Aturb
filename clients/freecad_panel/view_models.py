"""View models for the ATURB FreeCAD panel.

Pure Python: the standard library plus ``has_active_part`` from the panel's
``doc_sync`` module. No Qt, no FreeCAD. Every field is grounded in the JSON
the viewer server actually returns; nothing is invented or scraped from
formatted text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from clients.freecad_panel.doc_sync import has_active_part


@dataclass(frozen=True)
class ParamDiffRow:
    name: str
    before: str
    after: str


@dataclass(frozen=True)
class MetricDeltaRow:
    name: str
    before: str
    after: str


@dataclass(frozen=True)
class DiffCardModel:
    revision_id: str
    title: str
    param_diffs: tuple[ParamDiffRow, ...]
    metric_deltas: tuple[MetricDeltaRow, ...]
    warnings: tuple[str, ...]
    unchanged_count: int | None
    report_text: str


@dataclass(frozen=True)
class WorkspaceContext:
    active_revision: str
    part_id: str
    pending_revision: str
    has_part: bool
    history_count: int


def build_workspace_context(manifest: dict, history: dict) -> WorkspaceContext:
    """Build the header context from the real /api/manifest and /api/history dicts."""
    manifest = manifest if isinstance(manifest, dict) else {}
    history = history if isinstance(history, dict) else {}
    revisions = history.get("revisions")
    history_count = len(revisions) if isinstance(revisions, list) else 0
    active = history.get("active_revision")
    pending = history.get("pending_revision")
    part_id = manifest.get("part_id")
    return WorkspaceContext(
        active_revision=str(active) if active else "",
        part_id=str(part_id) if part_id else "",
        pending_revision=str(pending) if pending else "",
        has_part=has_active_part(manifest),
        history_count=history_count,
    )


def has_pending_sheet(payload: dict | None) -> bool:
    """True when the payload reports a pending ``sheet`` render.

    Reads the ``pending_renders`` list that the viewer exposes in
    ``/api/history`` and in the pending ``/api/edit`` response. A missing or
    malformed field means no sheet: the availability is never guessed.
    """
    renders = payload.get("pending_renders") if isinstance(
        payload, dict) else None
    return isinstance(renders, list) and "sheet" in renders


def _triples(value) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    if not isinstance(value, (list, tuple)):
        return rows
    for item in value:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            rows.append((str(item[0]), str(item[1]), str(item[2])))
    return rows


def _texts(value) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item) for item in value)


def _diff_model(revision_id: str, report, report_text: str) -> DiffCardModel:
    title = f"Proposed {revision_id}" if revision_id else "Proposed revision"
    if not isinstance(report, dict):
        return DiffCardModel(
            revision_id=revision_id,
            title=title,
            param_diffs=(),
            metric_deltas=(),
            warnings=(),
            unchanged_count=None,
            report_text=report_text,
        )
    param_diffs = tuple(
        ParamDiffRow(name, before, after)
        for name, before, after in _triples(report.get("param_changes"))
    )
    metric_deltas = tuple(
        MetricDeltaRow(name, before, after)
        for name, before, after in _triples(report.get("fact_changes"))
    )
    unchanged = report.get("params_unchanged")
    unchanged_count = len(unchanged) if isinstance(
        unchanged, (list, tuple)) else None
    return DiffCardModel(
        revision_id=revision_id,
        title=title,
        param_diffs=param_diffs,
        metric_deltas=metric_deltas,
        warnings=_texts(report.get("warnings")),
        unchanged_count=unchanged_count,
        report_text=report_text,
    )


def build_diff_card_model(edit_payload: dict) -> DiffCardModel:
    """Map a real /api/edit response onto a DiffCardModel.

    Reads only the keys the server returns: ``revision_id``, ``change_report``
    (the ``ChangeReport.to_dict()`` shape) and ``report_text``. A missing or
    empty ``change_report`` yields empty tuples and preserves ``report_text``.
    """
    payload = edit_payload if isinstance(edit_payload, dict) else {}
    revision_id = str(payload.get("revision_id") or "")
    report_text = str(payload.get("report_text") or "")
    return _diff_model(revision_id, payload.get("change_report"), report_text)


def build_pending_resume_model(pending_entry: dict) -> DiffCardModel:
    """Build the pending card shown when connecting to a workspace with a pending revision.

    Accepts either a full ``/api/history`` payload (with ``pending_revision``,
    ``pending_change_report``, ``pending_report_text`` and ``revisions``) or a
    single revision entry. The candidate ``.FCStd`` note is always included.
    """
    entry = pending_entry if isinstance(pending_entry, dict) else {}
    revisions = entry.get("revisions")
    revision_id = str(entry.get("pending_revision") or entry.get("id") or "")
    instruction = str(entry.get("instruction") or "").strip()
    if isinstance(revisions, list):
        for item in revisions:
            if isinstance(item, dict) and str(item.get("id") or "") == revision_id:
                instruction = str(item.get("instruction") or "").strip()
                break
    report = entry.get("pending_change_report")
    if report is None:
        report = entry.get("change_report")
    raw_report = str(entry.get("pending_report_text")
                     or entry.get("report_text") or "")
    model = _diff_model(revision_id, report, raw_report)
    lines = ["Candidate .FCStd is open in FreeCAD for review."]
    if instruction:
        lines.append(f"Instruction: {instruction}")
    if raw_report:
        lines.append(raw_report)
    return DiffCardModel(
        revision_id=model.revision_id,
        title=model.title,
        param_diffs=model.param_diffs,
        metric_deltas=model.metric_deltas,
        warnings=model.warnings,
        unchanged_count=model.unchanged_count,
        report_text="\n".join(lines),
    )


def format_receipt(action: str, revision_id: str, instruction: str = "") -> str:
    """Format one compact receipt line, e.g. ``Approved r0002 — Make both holes 12 mm``."""
    action = (action or "").strip() or "Done"
    revision_id = (revision_id or "").strip()
    instruction = (instruction or "").strip()
    head = f"{action} {revision_id}".strip()
    if instruction:
        return f"{head} — {instruction}"
    return head


@dataclass(frozen=True)
class FlatPatternSummary:
    lines: tuple[str, ...]
    can_download_dxf: bool


def _fmt_num(value) -> str:
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return str(value)


def flat_pattern_summary(manifest: dict) -> FlatPatternSummary | None:
    """Return a display summary of the flat pattern, or None when absent."""
    flat = manifest.get("flat_pattern") if isinstance(manifest, dict) else None
    if not isinstance(flat, dict):
        return None
    if flat.get("status") == "ok":
        lines = (
            f"Blank: {_fmt_num(flat.get('flat_length_mm'))} x "
            f"{_fmt_num(flat.get('flat_width_mm'))} mm",
            f"Thickness: {_fmt_num(flat.get('thickness_mm'))} mm",
            f"Bends: {flat.get('bend_count', '?')}",
            f"K-factor: {flat.get('k_factor', '?')}",
            f"Method: {flat.get('method', '')}",
        )
        return FlatPatternSummary(lines=lines, can_download_dxf=True)
    error = str(flat.get("error") or "unknown error")
    return FlatPatternSummary(
        lines=(f"Flat pattern unavailable: {error}",),
        can_download_dxf=False,
    )


@dataclass(frozen=True)
class ConstructResultCard:
    title: str
    lines: tuple[str, ...]
    is_error: bool


def construct_result_card(payload: dict) -> ConstructResultCard:
    """Summarize a /api/construct response for the feed."""
    payload = payload if isinstance(payload, dict) else {}
    completed = payload.get("steps_completed", 0)
    total = payload.get("total_steps", 0)
    active = str(payload.get("active_revision") or "")
    failed = str(payload.get("failed_step") or "")
    error = str(payload.get("error") or "")
    steps = payload.get("steps") if isinstance(
        payload.get("steps"), list) else []
    lines = [f"Steps: {completed}/{total}"]
    if active:
        lines.append(f"Active revision: {active}")
    for step in steps:
        if not isinstance(step, dict):
            continue
        sid = str(step.get("step_id") or "")
        title = str(step.get("title") or "")
        status = str(step.get("status") or "")
        lines.append(f"{sid} — {title}: {status}")
    if failed:
        lines.append(f"Failed at: {failed}")
    if error:
        lines.append(f"Error: {error}")
    is_error = bool(failed) or bool(error) or payload.get("status") != "ok"
    title = "Construct stopped" if is_error else "Construct complete"
    return ConstructResultCard(title=title, lines=tuple(lines), is_error=is_error)


def trace_duration(value) -> str:
    try:
        milliseconds = int(value)
    except (TypeError, ValueError):
        return ""
    return f"{milliseconds / 1000:.1f}s" if milliseconds >= 1000 else f"{milliseconds}ms"


def trace_header(events, in_progress: bool = False) -> str:
    events = [event for event in events if isinstance(event, dict)]
    if in_progress:
        title = str(events[-1].get("title")
                    or "working") if events else "starting"
        return f"Running · {title}"
    if not events:
        return "Last run · no events"
    duration = next((event.get("duration_ms") for event in reversed(events)
                     if event.get("kind") == "run_done" and event.get("duration_ms")), None)
    suffix = f" · {trace_duration(duration)}" if duration is not None else ""
    return f"Last run · {len(events)} events{suffix}"


def trace_payload_text(event: dict) -> str:
    payload = event.get("payload") if isinstance(event, dict) else {}
    payload = payload if isinstance(payload, dict) else {}
    lines = []
    for key, label in (("prompt_text", "Prompt sent"),
                       ("response_preview", "Response preview")):
        if payload.get(key):
            lines.extend([label, str(payload[key]), ""])
    metrics = {key: value for key, value in payload.items()
               if key not in {"prompt_text", "response_preview"}}
    if metrics:
        lines.append(json.dumps(metrics, indent=2, ensure_ascii=False))
    return "\n".join(lines).strip()

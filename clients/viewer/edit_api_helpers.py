"""Request, history and pending-revision helpers for the viewer edit API."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from email.message import Message
from io import BufferedIOBase
from pathlib import Path

from aturb.agent.change_report import format_change_report, read_change_report
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    RevisionError,
    WorkspaceHistory,
    is_verified_manifest,
    load_history,
    pending_revision,
    read_manifest,
)
from aturb.workspace.paths import PathEscapeError, resolve_inside
from clients.viewer.generate_api import validate_local_request
from clients.viewer.http_utils import ApiError, read_json_object
from clients.viewer.pending_files import render_names
from clients.viewer.workspace import LoadedWorkspace

HISTORY_FILE_NAME = "history.toml"
NO_EDIT_HANDLER = "editing is not available"
NO_ROLLBACK_HANDLER = "rollback is not available"
NO_APPROVAL_HANDLER = "approval is not available"
NO_REJECTION_HANDLER = "rejection is not available"
UNANSWERED = "the request could not be answered"

EditHandler = Callable[[LoadedWorkspace, str],
                       tuple[LoadedWorkspace | None, dict]]
RollbackHandler = Callable[[LoadedWorkspace, str],
                           tuple[LoadedWorkspace, dict]]
ApprovalHandler = Callable[[LoadedWorkspace, str],
                           tuple[LoadedWorkspace, dict]]


@dataclass(frozen=True)
class EditOutcome:
    """What one edit or rollback produced: the status, the body and the workspace."""

    status: int
    payload: dict
    workspace: LoadedWorkspace | None = None


def read_edit_instruction(headers: Message[str, str], rfile: BufferedIOBase,
                          bound_port: int, handler: EditHandler | None) -> str:
    """Read the instruction of one edit request, or refuse the request."""
    return _read_field(headers, rfile, bound_port, handler, "instruction",
                       NO_EDIT_HANDLER)


def read_rollback_revision(headers: Message[str, str], rfile: BufferedIOBase,
                           bound_port: int, handler: RollbackHandler | None) -> str:
    """Read the revision id of one rollback request, or refuse the request."""
    return _read_field(headers, rfile, bound_port, handler, "revision_id",
                       NO_ROLLBACK_HANDLER)


def read_approval_revision(headers: Message[str, str], rfile: BufferedIOBase,
                           bound_port: int, handler: ApprovalHandler | None) -> str:
    """Read the revision id of one approval request, or refuse the request."""
    return _read_field(headers, rfile, bound_port, handler, "revision_id",
                       NO_APPROVAL_HANDLER)


def read_rejection_revision(headers: Message[str, str], rfile: BufferedIOBase,
                            bound_port: int, handler: ApprovalHandler | None) -> str:
    """Read the revision id of one rejection request, or refuse the request."""
    return _read_field(headers, rfile, bound_port, handler, "revision_id",
                       NO_REJECTION_HANDLER)


def run_edit(handler: EditHandler | None, workspace: LoadedWorkspace,
             instruction: str) -> EditOutcome:
    """Run one edit and return what the endpoint answers.

    A busy service answers 409, a refused edit answers 422, a failure 500.
    """
    return _run(handler, workspace, instruction, NO_EDIT_HANDLER)


def run_rollback(handler: RollbackHandler | None, workspace: LoadedWorkspace,
                 revision_id: str) -> EditOutcome:
    """Run one rollback and return what the endpoint answers."""
    return _run(handler, workspace, revision_id, NO_ROLLBACK_HANDLER)


def run_approval(handler: ApprovalHandler | None, workspace: LoadedWorkspace,
                 revision_id: str) -> EditOutcome:
    """Run one approval and return what the endpoint answers."""
    return _run(handler, workspace, revision_id, NO_APPROVAL_HANDLER)


def run_rejection(handler: ApprovalHandler | None, workspace: LoadedWorkspace,
                  revision_id: str) -> EditOutcome:
    """Run one rejection and return what the endpoint answers."""
    return _run(handler, workspace, revision_id, NO_REJECTION_HANDLER)


def read_history_payload(workspace: LoadedWorkspace) -> dict:
    """Return the revision history of a workspace as a JSON-ready payload.

    The payload names no path of the host, only the fields of the revisions.
    The revision that waits for the approval and its change report are part of
    it, so a browser that reloads finds the approval that waits for it. A
    workspace without a history has no pending revision, so its payload keeps
    the fields it always had.
    """
    root = Path(workspace.history_root or workspace.root)
    if (root / HISTORY_FILE_NAME).is_file():
        try:
            history = load_history(root)
        except RevisionError:
            return {"has_history": True, "active_revision": None,
                    "editable": False, "revisions": [],
                    "pending_revision": None, "pending_change_report": None,
                    "pending_report_text": "", "pending_renders": []}
        return {"has_history": True, "active_revision": history.active_revision,
                "editable": True,
                "revisions": [_revision(e) for e in history.revisions],
                **_pending_fields(root, history)}
    return {"has_history": False, "active_revision": None,
            "editable": is_verified_manifest(workspace.manifest),
            "revisions": []}


def _read_field(headers: Message[str, str], rfile: BufferedIOBase, bound_port: int,
                handler: object | None, field: str, missing: str) -> str:
    """Read one text field of one request, or refuse the request.

    The order is fixed: the local host and origin, then the handler, then the
    length of the body, and only then the body. A refusal never reads it.
    """
    reason = validate_local_request(
        headers.get("Host"), headers.get("Origin"), bound_port)
    if reason is not None:
        raise ApiError(403, reason)
    if handler is None:
        raise ApiError(503, missing)
    payload = read_json_object(headers, rfile)
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, f"the {field} is missing or empty")
    return value.strip()


def _run(handler: EditHandler | RollbackHandler | None, workspace: LoadedWorkspace,
         value: str, missing: str) -> EditOutcome:
    """Run one mutating request and return what the endpoint answers."""
    if handler is None:
        return EditOutcome(503, {"error": missing})
    try:
        loaded, payload = handler(workspace, value)
    except ApiError as exc:
        return EditOutcome(exc.status, {"error": exc.message})
    except Exception:
        return EditOutcome(500, {"error": UNANSWERED})
    return EditOutcome(200, payload, loaded)


def _pending_fields(root: Path, history: WorkspaceHistory) -> dict:
    """Return the pending revision, its change report and its renders.

    A history that holds more than one pending revision is inconsistent and a
    report that cannot be read is advisory: neither stops the history, and
    neither names a path of the host. The render names come from the manifest
    of the pending revision, so a client learns which views it may ask for.
    """
    empty = {"pending_revision": None, "pending_change_report": None,
             "pending_report_text": "", "pending_renders": []}
    try:
        pending = pending_revision(history)
    except RevisionError:
        return empty
    if pending is None:
        return empty
    renders = _render_names_of_revision(root, pending)
    try:
        report = read_change_report(resolve_inside(root, pending.rel_dir))
    except (RevisionError, PathEscapeError, OSError):
        return {"pending_revision": pending.id, "pending_change_report": None,
                "pending_report_text": "", "pending_renders": renders}
    if report is None:
        return {"pending_revision": pending.id, "pending_change_report": None,
                "pending_report_text": "", "pending_renders": renders}
    return {"pending_revision": pending.id,
            "pending_change_report": report.to_dict(),
            "pending_report_text": format_change_report(report),
            "pending_renders": renders}


def _pending_render_names(root: Path) -> list[str]:
    """Return the render view names of the pending revision of a workspace.

    A workspace without a pending revision, or with a manifest that cannot be
    read, yields an empty list: the availability of a render is never guessed.
    """
    try:
        history = load_history(root)
        pending = pending_revision(history)
    except RevisionError:
        return []
    if pending is None:
        return []
    return _render_names_of_revision(root, pending)


def _render_names_of_revision(root: Path, pending) -> list[str]:
    """Return the render view names of the manifest of one revision."""
    try:
        rev_dir = resolve_inside(root, pending.rel_dir)
        manifest = read_manifest(rev_dir / MANIFEST_FILE_NAME)
    except (RevisionError, PathEscapeError, OSError, ValueError):
        return []
    return render_names(manifest)


def _has_pending(base_root: Path) -> bool:
    """True when a revision of the history waits for approval."""
    try:
        return pending_revision(load_history(base_root)) is not None
    except RevisionError:
        return False


def _revision(entry) -> dict:
    """Return one revision of a history as a JSON-ready payload."""
    return {"id": entry.id, "parent": entry.parent, "kind": entry.kind,
            "status": entry.status, "stop_reason": entry.stop_reason,
            "instruction": entry.instruction, "attempts": entry.attempts,
            "prompt_version": entry.prompt_version}

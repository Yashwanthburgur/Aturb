"""The history, edit, approval and rollback endpoints of the viewer client.

The module holds the serialization of a revision history, the safe reading of
the mutating request bodies, and the server-side service that edits a
workspace, approves or rejects a pending revision and rolls a revision back.
The service calls the expectation-free edit of the core, so the viewer never
reimplements the generation path. The configuration, the pack, the runner and
the model client are resolved when a request arrives, never when the viewer
starts, so a read-only viewer needs neither a configuration nor a credential.
Every answer is sanitized: the paths of the host are stripped and the
credential of the environment is redacted.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from email.message import Message
from io import BufferedIOBase
from pathlib import Path
from typing import cast

from aturb.agent.change_report import format_change_report, read_change_report
from aturb.agent.config import agent_settings, read_api_key
from aturb.agent.model import HttpModelClient
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    RevisionError,
    WorkspaceHistory,
    approve_revision,
    is_verified_manifest,
    load_history,
    pending_revision,
    read_manifest,
    reject_revision,
    rollback_revision,
)
from aturb.agent.types import ModelClient
from aturb.config import active_pack, load_config, timeout_s
from aturb.packs import default_packs_root, discover, load_runner
from aturb.workspace.paths import PathEscapeError, resolve_inside
from clients.viewer.generate_api import validate_local_request
from clients.viewer.http_utils import (
    MAX_BODY_BYTES as MAX_BODY_BYTES,
)
from clients.viewer.http_utils import (
    ApiError,
    SafeModelClient,
    configured_secrets,
    read_json_object,
    sanitize_message,
)
from clients.viewer.pending_files import render_names
from clients.viewer.workspace import LoadedWorkspace, load_workspace

HISTORY_FILE_NAME = "history.toml"
NO_EDIT_HANDLER = "editing is not available"
NO_ROLLBACK_HANDLER = "rollback is not available"
NO_APPROVAL_HANDLER = "approval is not available"
NO_REJECTION_HANDLER = "rejection is not available"
BUSY_MESSAGE = "another edit is already running"
ROLLBACK_REFUSED = "the revision cannot be selected"
APPROVAL_REFUSED = "the revision cannot be approved"
REJECTION_REFUSED = "the revision cannot be rejected"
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


def service_method(handler: object, name: str) -> ApprovalHandler | None:
    """Return a method of the service that owns a handler, or None.

    The viewer is started with the bound methods of the edit service, so the
    approval and the rejection are the methods of that same service. A handler
    that is not a method of a service has neither of them.
    """
    owner = getattr(handler, "__self__", None)
    method = getattr(owner, name, None)
    if not callable(method):
        return None
    return cast("ApprovalHandler", method)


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


class EditService:
    """The server-side edit, approval and rollback service of the viewer.

    The seams are resolved when a request arrives, never when the viewer
    starts. One edit runs at a time and the lock is the one of the generation
    service, so a generation, an edit, an approval and a rollback never race.
    """

    def __init__(self, *, config_loader: Callable[[], dict] = load_config,
                 config_path: Path | None = None,
                 packs_root: Path | None = None,
                 client_factory: Callable[[dict, str],
                                          ModelClient] | None = None,
                 lock: threading.Lock | None = None, trace_buffer=None) -> None:
        """Take the seams the tests replace and the lock the services share."""
        self._config_loader = config_loader
        self._config_path = (Path(config_path)
                             if config_path is not None else None)
        self._packs_root = (Path(packs_root) if packs_root is not None
                            else default_packs_root())
        self._client_factory = client_factory or _default_client_factory
        self._lock = lock if lock is not None else threading.Lock()
        self._trace_buffer = trace_buffer

    def edit(self, workspace: LoadedWorkspace, instruction: str
             ) -> tuple[LoadedWorkspace | None, dict]:
        """Edit the active revision of a workspace and return the outcome.

        The new revision waits for the approval of the browser, so the active
        revision stays put until it is approved. The workspace is reloaded
        after the edit, so the viewer follows the active revision: the last
        verified one while the new one waits for its approval.
        """
        if not isinstance(instruction, str) or not instruction.strip():
            raise ApiError(400, "the instruction is empty")
        if not self._lock.acquire(blocking=False):
            raise ApiError(409, BUSY_MESSAGE)
        try:
            return self._edit(workspace, instruction.strip())
        finally:
            self._lock.release()

    def rollback(self, workspace: LoadedWorkspace, revision_id: str
                 ) -> tuple[LoadedWorkspace, dict]:
        """Make a verified revision the active one and return the history."""
        if not isinstance(revision_id, str) or not revision_id.strip():
            raise ApiError(400, "the revision id is empty")
        if not self._lock.acquire(blocking=False):
            raise ApiError(409, BUSY_MESSAGE)
        try:
            return self._rollback(workspace, revision_id.strip())
        finally:
            self._lock.release()

    def approve(self, workspace: LoadedWorkspace, revision_id: str
                ) -> tuple[LoadedWorkspace, dict]:
        """Approve the pending revision and make it the active one.

        The revision folder is never touched: only the history changes, so the
        viewer follows the approved revision at once.
        """
        return self._decide(workspace, revision_id, approve_revision,
                            "approved", APPROVAL_REFUSED)

    def reject(self, workspace: LoadedWorkspace, revision_id: str
               ) -> tuple[LoadedWorkspace, dict]:
        """Reject the pending revision and keep the active revision as it is.

        The revision folder stays on disk: a rejected revision is never
        deleted.
        """
        return self._decide(workspace, revision_id, reject_revision,
                            "rejected", REJECTION_REFUSED)

    def _edit(self, workspace: LoadedWorkspace, instruction: str
              ) -> tuple[LoadedWorkspace | None, dict]:
        """Resolve the seams, run the edit and reload the workspace."""
        from aturb.agent.edit import edit_part

        base_root = _base_root(workspace)
        settings: dict | None = None
        try:
            cfg = self._load_config()
            settings = agent_settings(cfg)
            name = active_pack(cfg)
            manifests = discover(self._packs_root)
            if name not in manifests:
                raise ApiError(422, "the active pack is not installed")
            runner = load_runner(name, cfg, self._packs_root)
            seconds = timeout_s(cfg)
            api_key = read_api_key(settings)
            client = self._client_factory(settings, api_key)
            client = SafeModelClient(
                client, configured_secrets(settings) + (api_key,))
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError(422, sanitize_message(str(exc), settings)) from None
        try:
            result = edit_part(base_root, instruction, client, runner, settings,
                               manifests[name], seconds, require_approval=True)
        except RevisionError as exc:
            raise ApiError(422, sanitize_message(str(exc), settings)) from None
        except Exception as exc:
            raise ApiError(422, sanitize_message(str(exc), settings)) from None
        report = result.change_report
        payload = {"revision_id": result.revision_id,
                   "parent_revision": result.parent_revision,
                   "active_revision": result.active_revision, "promoted": result.promoted,
                   "status": result.status, "stop_reason": result.generate.stop_reason,
                   "attempts": result.generate.attempts,
                   "error": sanitize_message(result.error, settings),
                   "question": result.question,
                   "change_report": report.to_dict() if report is not None else None,
                   "report_text": format_change_report(report) if report is not None else ""}
        if result.status == "pending":
            payload["pending_renders"] = _pending_render_names(base_root)
        if result.status == "question":
            return None, payload
        try:
            loaded = load_workspace(base_root)
        except Exception as exc:
            raise ApiError(422, sanitize_message(str(exc), settings)) from None
        return loaded, payload

    def _load_config(self) -> dict:
        """Return the configuration of the service.

        The path of the command line wins over the loader of the tests, so a
        viewer that was started with a configuration file uses that file.
        """
        if self._config_path is not None:
            return load_config(self._config_path)
        return self._config_loader()

    def _rollback(self, workspace: LoadedWorkspace, revision_id: str
                  ) -> tuple[LoadedWorkspace, dict]:
        """Select a verified revision and reload the workspace."""
        base_root = _base_root(workspace)
        try:
            rollback_revision(base_root, revision_id)
        except RevisionError:
            raise ApiError(422 if _has_pending(base_root) else 400,
                           ROLLBACK_REFUSED) from None
        except Exception:
            raise ApiError(422, ROLLBACK_REFUSED) from None
        try:
            loaded = load_workspace(base_root)
        except Exception:
            raise ApiError(422, ROLLBACK_REFUSED) from None
        return loaded, read_history_payload(loaded)

    def _decide(self, workspace: LoadedWorkspace, revision_id: str,
                decide: Callable[[Path, str], WorkspaceHistory], status: str,
                refused: str) -> tuple[LoadedWorkspace, dict]:
        """Approve or reject one pending revision and reload the workspace.

        The lock is the one of the edit, so an approval never races an edit.
        A revision that is not waiting for approval is refused with 422, and
        the answer names no path of the host.
        """
        if not isinstance(revision_id, str) or not revision_id.strip():
            raise ApiError(400, "the revision id is empty")
        if not self._lock.acquire(blocking=False):
            raise ApiError(409, BUSY_MESSAGE)
        try:
            base_root = _base_root(workspace)
            try:
                decide(base_root, revision_id.strip())
            except RevisionError:
                raise ApiError(422, refused) from None
            except Exception:
                raise ApiError(422, refused) from None
            try:
                loaded = load_workspace(base_root)
            except Exception:
                raise ApiError(422, refused) from None
            payload = {"status": status, "revision_id": revision_id.strip(),
                       "active_revision": loaded.active_revision}
            payload.update(read_history_payload(loaded))
            return loaded, payload
        finally:
            self._lock.release()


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


def _base_root(workspace: LoadedWorkspace) -> Path:
    """Return the folder that owns the history of a workspace."""
    return Path(workspace.history_root or workspace.root)


def _default_client_factory(settings: dict, api_key: str) -> ModelClient:
    """Build the model client of the configuration, on the server only."""
    return HttpModelClient.from_settings(settings, api_key)

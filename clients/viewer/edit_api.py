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
from pathlib import Path
from typing import cast

from aturb.agent.change_report import format_change_report
from aturb.agent.config import agent_settings, read_api_key
from aturb.agent.model import HttpModelClient
from aturb.agent.revisions import (
    RevisionError,
    WorkspaceHistory,
    approve_revision,
    reject_revision,
    rollback_revision,
)
from aturb.agent.types import ModelClient
from aturb.config import active_pack, load_config, timeout_s
from aturb.packs import default_packs_root, discover, load_runner
from clients.viewer.edit_api_helpers import HISTORY_FILE_NAME as HISTORY_FILE_NAME
from clients.viewer.edit_api_helpers import NO_APPROVAL_HANDLER as NO_APPROVAL_HANDLER
from clients.viewer.edit_api_helpers import NO_EDIT_HANDLER as NO_EDIT_HANDLER
from clients.viewer.edit_api_helpers import NO_REJECTION_HANDLER as NO_REJECTION_HANDLER
from clients.viewer.edit_api_helpers import NO_ROLLBACK_HANDLER as NO_ROLLBACK_HANDLER
from clients.viewer.edit_api_helpers import UNANSWERED as UNANSWERED
from clients.viewer.edit_api_helpers import ApprovalHandler as ApprovalHandler
from clients.viewer.edit_api_helpers import EditHandler as EditHandler
from clients.viewer.edit_api_helpers import EditOutcome as EditOutcome
from clients.viewer.edit_api_helpers import RollbackHandler as RollbackHandler
from clients.viewer.edit_api_helpers import _has_pending as _has_pending
from clients.viewer.edit_api_helpers import _pending_fields as _pending_fields
from clients.viewer.edit_api_helpers import _pending_render_names as _pending_render_names
from clients.viewer.edit_api_helpers import _read_field as _read_field
from clients.viewer.edit_api_helpers import _render_names_of_revision as _render_names_of_revision
from clients.viewer.edit_api_helpers import _revision as _revision
from clients.viewer.edit_api_helpers import _run as _run
from clients.viewer.edit_api_helpers import read_approval_revision as read_approval_revision
from clients.viewer.edit_api_helpers import read_edit_instruction as read_edit_instruction
from clients.viewer.edit_api_helpers import read_history_payload as read_history_payload
from clients.viewer.edit_api_helpers import read_rejection_revision as read_rejection_revision
from clients.viewer.edit_api_helpers import read_rollback_revision as read_rollback_revision
from clients.viewer.edit_api_helpers import run_approval as run_approval
from clients.viewer.edit_api_helpers import run_edit as run_edit
from clients.viewer.edit_api_helpers import run_rejection as run_rejection
from clients.viewer.edit_api_helpers import run_rollback as run_rollback
from clients.viewer.http_utils import (
    MAX_BODY_BYTES as MAX_BODY_BYTES,
)
from clients.viewer.http_utils import (
    ApiError,
    SafeModelClient,
    configured_secrets,
    sanitize_message,
)
from clients.viewer.workspace import LoadedWorkspace, load_workspace

BUSY_MESSAGE = "another edit is already running"
ROLLBACK_REFUSED = "the revision cannot be selected"
APPROVAL_REFUSED = "the revision cannot be approved"
REJECTION_REFUSED = "the revision cannot be rejected"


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
        from aturb.agent.drift import parse_drift_config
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
            drift_cfg = parse_drift_config(cfg)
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
                               manifests[name], seconds, require_approval=True,
                               drift_config=drift_cfg)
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


def _base_root(workspace: LoadedWorkspace) -> Path:
    """Return the folder that owns the history of a workspace."""
    return Path(workspace.history_root or workspace.root)


def _default_client_factory(settings: dict, api_key: str) -> ModelClient:
    """Build the model client of the configuration, on the server only."""
    return HttpModelClient.from_settings(settings, api_key)

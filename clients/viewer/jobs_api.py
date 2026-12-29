"""Background job endpoints of the viewer client.

The endpoints start one mutating CAD agent workflow at a time on the
single-slot ``JobManager`` of the server, answer the progress polls of the
browser and cancel a running job cooperatively. The local host and origin
are checked before any body is read, exactly as the synchronous endpoints
do, and every refusal is a structured JSON body that names no host path.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from aturb.agent.cancel import check_cancelled
from clients.viewer.construct_api import run_construct
from clients.viewer.edit_api import run_edit
from clients.viewer.generate_api import (
    ApiError,
    run_generation,
    validate_local_request,
)
from clients.viewer.http_utils import read_content_length
from clients.viewer.jobs import JobBusyError, JobNotFoundError

JOBS_PREFIX = "/api/jobs/"
JOB_KINDS = ("generate", "edit", "construct")
CONSTRUCT_OPTIONAL_KEYS = ("max_steps", "part_id", "render_views", "spec")


def _require_local(handler) -> None:
    """Refuse any request that does not come from the local viewer page."""
    reason = validate_local_request(
        handler.headers.get("Host"), handler.headers.get("Origin"),
        handler.viewer.bound_port)
    if reason is not None:
        raise ApiError(403, reason)


def _read_json_object(handler, optional: bool = False) -> dict:
    """Read the JSON object body of one request, or refuse the request."""
    if optional:
        raw = handler.headers.get("Content-Length")
        if raw is None or raw.strip() == "0":
            return {}
    length = read_content_length(handler.headers)
    try:
        payload = json.loads(handler.rfile.read(length).decode("utf-8"))
    except UnicodeDecodeError:
        raise ApiError(400, "the request body is not UTF-8") from None
    except ValueError:
        raise ApiError(400, "the request body is not JSON") from None
    if not isinstance(payload, dict):
        raise ApiError(400, "the request body is not a JSON object")
    return payload


def get_jobs(handler) -> None:
    """Answer GET /api/jobs with the active job and the recent jobs."""
    _require_local(handler)
    manager = handler.viewer.job_manager
    handler._send_json(
        200, {"active": manager.active(), "jobs": manager.list_jobs()})


def get_job(handler, remainder: str) -> None:
    """Answer GET /api/jobs/<job_id> with one job snapshot."""
    _require_local(handler)
    job_id = remainder.rstrip("/")
    if not job_id or "/" in job_id:
        raise ApiError(404, "unknown endpoint")
    query = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
    try:
        after = int(query.get("after", ["0"])[0])
        include = query.get("include_prompts", ["1"])[0]
        if after < 0 or include not in {"0", "1"}:
            raise ValueError
    except (ValueError, IndexError):
        raise ApiError(400, "invalid job query") from None
    try:
        snapshot = handler.viewer.job_manager.get(
            job_id, after_seq=after, include_prompts=(include == "1"))
    except JobNotFoundError as exc:
        raise ApiError(404, str(exc)) from None
    handler._send_json(200, snapshot)


def dispatch_post(handler, path: str) -> None:
    """Route one POST path to the job start or the job cancel endpoint."""
    if path == "/api/jobs/start":
        return post_start(handler)
    if path.startswith(JOBS_PREFIX) and path.endswith("/cancel"):
        job_id = path[len(JOBS_PREFIX):-len("/cancel")]
        if not job_id or "/" in job_id:
            raise ApiError(404, "unknown endpoint")
        return post_cancel(handler, job_id)
    raise ApiError(404, "unknown endpoint")


def post_start(handler) -> None:
    """Start one background job from the JSON body of the request."""
    _require_local(handler)
    payload = _read_json_object(handler)
    kind = str(payload.get("kind", "")).strip()
    if kind not in JOB_KINDS:
        raise ApiError(400, "the kind must be generate, edit or construct")
    viewer = handler.viewer
    target = _build_target(viewer, kind, payload)
    try:
        snapshot = viewer.job_manager.start(
            kind, target,
            persist_dir=Path(
                viewer.workspace.history_root or viewer.workspace.root))
    except JobBusyError as exc:
        handler._send_json(
            409, {"error": str(exc), "active_job_id": exc.active_job_id})
        return
    handler._send_json(202, snapshot)


def post_cancel(handler, job_id: str) -> None:
    """Request the cooperative cancellation of one queued or running job."""
    _require_local(handler)
    body = _read_json_object(handler, optional=True)
    reason = str(body.get("reason") or "cancelled by user")
    try:
        snapshot = handler.viewer.job_manager.cancel(job_id, reason)
    except JobNotFoundError as exc:
        raise ApiError(404, str(exc)) from None
    handler._send_json(200, snapshot)


def _build_target(viewer, kind: str, payload: dict):
    """Build the job target closure, refusing a bad request before the start."""
    if kind == "generate":
        if viewer.generate_handler is None:
            raise ApiError(503, "generation is not available")
        requirement = _required_text(payload, "requirement")

        def target():
            outcome = run_generation(viewer.generate_handler, requirement)
            return _apply_outcome(viewer, outcome)
        return target
    if kind == "edit":
        if viewer.edit_handler is None:
            raise ApiError(503, "editing is not available")
        instruction = _required_text(payload, "instruction")

        def target():
            outcome = run_edit(viewer.edit_handler,
                               viewer.workspace, instruction)
            return _apply_outcome(viewer, outcome)
        return target
    if viewer.construct_handler is None:
        raise ApiError(503, "construction is not available")
    requirement = _required_text(payload, "requirement")
    options = {"prompt": requirement}
    for key in CONSTRUCT_OPTIONAL_KEYS:
        if key in payload:
            options[key] = payload[key]

    def target():
        outcome = run_construct(viewer.construct_handler,
                                viewer.workspace, options)
        return _apply_outcome(viewer, outcome)
    return target


def _required_text(payload: dict, field: str) -> str:
    """Return one non-empty string field of the body, or refuse the request."""
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, f"the {field} is missing or empty")
    return value.strip()


def _apply_outcome(viewer, outcome):
    """Apply one finished job outcome to the viewer and return its payload."""
    check_cancelled()
    if getattr(outcome, "workspace", None) is not None:
        viewer.set_workspace(outcome.workspace)
    if outcome.status >= 400:
        message = (outcome.payload or {}).get(
            "error") or f"job failed ({outcome.status})"
        raise ApiError(outcome.status, str(message))
    return outcome.payload

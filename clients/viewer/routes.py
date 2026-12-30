"""Path dispatch for the viewer server.

The tables map a path (or a prefix) to a handler function. Each handler
takes the viewer handler instance and, for prefix routes, the remainder of
the path, and sends the response itself. The POST handlers call the same
``read_*`` functions as before, so the local host and origin checks still
run before any body is read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, cast

from clients.viewer import assembly_edit_api, jobs_api, report_api, settings_api, spec_api
from clients.viewer.assembly_api import AssemblyWorkspaceError, assembly_payload
from clients.viewer.construct_api import read_construct_request, run_construct
from clients.viewer.edit_api import (
    read_approval_revision,
    read_edit_instruction,
    read_history_payload,
    read_rejection_revision,
    read_rollback_revision,
    run_approval,
    run_edit,
    run_rejection,
    run_rollback,
)
from clients.viewer.generate_api import (
    ApiError,
    read_requirement,
    run_generation,
)
from clients.viewer.pending_files import render_names
from clients.viewer.trace_state import run_traced, trace_response
from clients.viewer.workspace import (
    LoadedWorkspace,
    WorkspaceError,
    resolve_artifact,
)

if TYPE_CHECKING:
    from clients.viewer.server import ViewerHandler

FILE_PREFIX = "/api/files/"
PENDING_FILES_PREFIX = "/api/pending/files/"
RENDER_PREFIX = "/api/renders/"
PENDING_RENDER_PREFIX = "/api/pending/renders/"
REPORT_PREFIX = report_api.REPORT_PREFIX
FLAT_PATTERN_PATH = "/api/flat-pattern/dxf"
GENERATE_PATH = "/api/generate"
HISTORY_PATH = "/api/history"
EDIT_PATH = "/api/edit"
CONSTRUCT_PATH = "/api/construct"
TRACE_PATH = "/api/trace"
JOBS_PATH = "/api/jobs"
JOBS_PREFIX = "/api/jobs/"
ROLLBACK_PATH = "/api/rollback"
APPROVE_PATH = "/api/approve"
REJECT_PATH = "/api/reject"
ASSEMBLY_HISTORY_PATH = "/api/assembly/history"
ASSEMBLY_EDIT_PATH = "/api/assembly/edit"
ASSEMBLY_ROLLBACK_PATH = "/api/assembly/rollback"
ASSET_MISSING = "the requested asset is not available"


def engineering_facts(workspace: LoadedWorkspace) -> dict | None:
    """Return the engineering facts of the exported STEP of a workspace.

    The facts are measured from the STEP file of the active revision. The
    result is None when the workspace declares no STEP file or when the file
    cannot be read: the measurement is advisory and never fails the manifest.
    The measuring library is imported here, so a viewer that never asks for
    the manifest never loads it.
    """
    from aturb.verify.engineering import analyze_step
    from aturb.verify.step import StepLoadError

    try:
        step = resolve_artifact(workspace, "step_file")
    except WorkspaceError:
        return None
    try:
        return analyze_step(step).to_dict()
    except (StepLoadError, OSError, ValueError):
        return None
    except Exception:
        # A measurement is advisory: it never stops the manifest.
        return None


def assembly_facts(workspace: LoadedWorkspace) -> dict | None:
    """Return the assembly payload of the workspace, or None.

    The payload is read from the result file of the assembly. A workspace that
    is not an assembly workspace has no payload, and a result file that cannot
    be read never stops the manifest.
    """
    try:
        return assembly_payload(workspace.root)
    except (AssemblyWorkspaceError, OSError, ValueError):
        return None


def _get_index(handler: ViewerHandler) -> None:
    handler._serve_asset("index.html")


def _get_manifest(handler: ViewerHandler) -> None:
    payload = dict(handler.viewer.workspace.manifest)
    payload["renders"] = render_names(handler.viewer.workspace.manifest)
    payload["engineering"] = engineering_facts(handler.viewer.workspace)
    payload["assembly"] = assembly_facts(handler.viewer.workspace)
    payload["empty"] = bool(handler.viewer.workspace.empty)
    handler._send_json(200, payload)


def _get_history(handler: ViewerHandler) -> None:
    handler._send_json(200, read_history_payload(handler.viewer.workspace))


def _get_trace(handler: ViewerHandler) -> None:
    trace_response(handler)


def _get_assembly_history(handler: ViewerHandler) -> None:
    handler._send_json(200, assembly_edit_api.read_assembly_history_payload(
        handler.viewer.assembly_edit_service))


def _get_mesh(handler: ViewerHandler) -> None:
    handler._serve_mesh()


def _get_flat_pattern(handler: ViewerHandler) -> None:
    handler._serve_flat_pattern()


def _get_file(handler: ViewerHandler, rest: str) -> None:
    handler._serve_file(rest)


def _get_pending_file(handler: ViewerHandler, rest: str) -> None:
    handler._serve_pending_file(rest)


def _get_render(handler: ViewerHandler, rest: str) -> None:
    handler._serve_render(rest)


def _get_pending_render(handler: ViewerHandler, rest: str) -> None:
    handler._serve_pending_render(rest)


GET_ROUTES: dict[str, Callable[[ViewerHandler], None]] = {
    "/": _get_index,
    "/api/manifest": _get_manifest,
    HISTORY_PATH: _get_history,
    TRACE_PATH: _get_trace,
    JOBS_PATH: jobs_api.get_jobs,
    "/api/spec": spec_api.get_spec,
    ASSEMBLY_HISTORY_PATH: _get_assembly_history,
    "/api/mesh": _get_mesh,
    FLAT_PATTERN_PATH: _get_flat_pattern,
    settings_api.SETTINGS_PATH: settings_api.get_settings,
}

GET_PREFIX_ROUTES: tuple[tuple[str, Callable[[ViewerHandler, str], None]], ...] = (
    (FILE_PREFIX, _get_file),
    (PENDING_FILES_PREFIX, _get_pending_file),
    (RENDER_PREFIX, _get_render),
    (PENDING_RENDER_PREFIX, _get_pending_render),
    (JOBS_PREFIX, jobs_api.get_job),
    (REPORT_PREFIX, report_api.get_report),
)


def dispatch_get(handler: ViewerHandler, path: str) -> None:
    """Route one GET path to its handler, falling back to the asset server."""
    route = GET_ROUTES.get(path)
    if route is not None:
        route(handler)
        return
    for prefix, prefix_route in GET_PREFIX_ROUTES:
        if path.startswith(prefix):
            prefix_route(handler, path[len(prefix):])
            return
    handler._serve_asset(path[1:])


def _finish_outcome(handler: ViewerHandler, outcome) -> None:
    if outcome.workspace is not None:
        handler.viewer.set_workspace(outcome.workspace)
    handler._send_json(outcome.status, outcome.payload)


def _revision_outcome(handler: ViewerHandler, reader, runner, service):
    """Read one revision id and run the service that acts on it."""
    revision_id = reader(handler.headers, handler.rfile,
                         handler.viewer.bound_port, service)
    return runner(service, handler.viewer.workspace, revision_id)


def _post_generate(handler: ViewerHandler) -> None:
    requirement = read_requirement(
        handler.headers, handler.rfile, handler.viewer.bound_port,
        handler.viewer.generate_handler)
    outcome = run_traced(handler.viewer, run_generation,
                         handler.viewer.generate_handler, requirement)
    _finish_outcome(handler, outcome)


def _post_edit(handler: ViewerHandler) -> None:
    instruction = read_edit_instruction(
        handler.headers, handler.rfile, handler.viewer.bound_port,
        handler.viewer.edit_handler)
    outcome = run_traced(handler.viewer, run_edit,
                         handler.viewer.edit_handler, handler.viewer.workspace, instruction)
    _finish_outcome(handler, outcome)


def _post_construct(handler: ViewerHandler) -> None:
    options = read_construct_request(
        handler.headers, handler.rfile, handler.viewer.bound_port,
        handler.viewer.construct_handler)
    outcome = run_traced(handler.viewer, run_construct,
                         handler.viewer.construct_handler, handler.viewer.workspace, options)
    _finish_outcome(handler, outcome)


def _post_rollback(handler: ViewerHandler) -> None:
    outcome = _revision_outcome(
        handler, read_rollback_revision, run_rollback,
        handler.viewer.rollback_handler)
    _finish_outcome(handler, outcome)


def _post_approve(handler: ViewerHandler) -> None:
    outcome = _revision_outcome(
        handler, read_approval_revision, run_approval,
        handler.viewer.approve_handler)
    _finish_outcome(handler, outcome)


def _post_reject(handler: ViewerHandler) -> None:
    outcome = _revision_outcome(
        handler, read_rejection_revision, run_rejection,
        handler.viewer.reject_handler)
    _finish_outcome(handler, outcome)


def _assembly_service(handler: ViewerHandler):
    return cast("assembly_edit_api.AssemblyEditService",
                handler.viewer.assembly_edit_service)


def _post_assembly_edit(handler: ViewerHandler) -> None:
    service = _assembly_service(handler)
    instruction = assembly_edit_api.read_assembly_instruction(
        handler.headers, handler.rfile, handler.viewer.bound_port, service)
    handler._send_json(200, service.edit(instruction))


def _post_assembly_rollback(handler: ViewerHandler) -> None:
    service = _assembly_service(handler)
    revision_id = assembly_edit_api.read_assembly_revision(
        handler.headers, handler.rfile, handler.viewer.bound_port, service)
    handler._send_json(200, service.rollback(revision_id))


POST_ROUTES: dict[str, Callable[[ViewerHandler], None]] = {
    GENERATE_PATH: _post_generate,
    EDIT_PATH: _post_edit,
    CONSTRUCT_PATH: _post_construct,
    ROLLBACK_PATH: _post_rollback,
    APPROVE_PATH: _post_approve,
    REJECT_PATH: _post_reject,
    ASSEMBLY_EDIT_PATH: _post_assembly_edit,
    ASSEMBLY_ROLLBACK_PATH: _post_assembly_rollback,
}


def dispatch_post(handler: ViewerHandler, path: str) -> None:
    """Route one POST path to its handler.

    Raises ``ApiError(404)`` for an unknown endpoint, exactly as the inline
    dispatch did before the split.
    """
    if path.startswith("/api/spec"):
        return spec_api.dispatch_post(handler, path)
    if path.startswith(JOBS_PREFIX):
        return jobs_api.dispatch_post(handler, path)
    if (path == settings_api.SETTINGS_PATH
            or path.startswith(settings_api.SETTINGS_PREFIX)):
        return settings_api.dispatch_post(handler, path)
    route = POST_ROUTES.get(path)
    if route is None:
        raise ApiError(404, "unknown endpoint")
    route(handler)

"""Serve the open workspace over loopback-only HTTP.

The viewer is a local, single-user tool: the server binds to the loopback
address and it never writes into the workspace itself. The request never
carries a path: it names a kind, a browser asset or an endpoint, and the
server resolves all three itself. Every error is a structured JSON body that
names no path of the host.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlsplit

from clients.viewer import assembly_edit_api, routes
from clients.viewer.construct_api import ConstructHandler
from clients.viewer.edit_api import (
    EditHandler,
    RollbackHandler,
    service_method,
)
from clients.viewer.generate_api import ApiError, GenerateHandler
from clients.viewer.jobs import JobManager
from clients.viewer.pending_files import (
    resolve_pending_artifact,
    resolve_pending_render,
    resolve_render,
)
from clients.viewer.routes import ASSET_MISSING
from clients.viewer.trace_state import LiveTraceBuffer
from clients.viewer.workspace import (
    DECLARED_ARTIFACT_KINDS,
    ArtifactMissingError,
    LoadedWorkspace,
    WorkspaceError,
    resolve_artifact,
    resolve_flat_pattern,
)

LOOPBACK_HOST = "127.0.0.1"  # starting default
DEFAULT_PORT = 0  # starting default
PORT_ENV = "ATURB_VIEW_PORT"
MAX_PORT = 65535
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")

STATIC_DIR = Path(__file__).resolve().parent / "static"

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

ENCODED_TRAVERSAL = ("%2e", "%2f", "%5c")

_DISCONNECT_ERRORS = (
    BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def resolve_port(env: Mapping[str, str] | None = None) -> int:
    """Return the port to bind, from the environment or from the default.

    ``ATURB_VIEW_PORT`` pins the port; without it the operating system chooses
    one. Raises ``ValueError`` when the variable names no port number.
    """
    source = os.environ if env is None else env
    raw = source.get(PORT_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_PORT
    try:
        port = int(raw.strip())
    except ValueError as exc:
        raise ValueError(
            f"{PORT_ENV} must be a port number, got {raw!r}") from exc
    if port < 0 or port > MAX_PORT:
        raise ValueError(
            f"{PORT_ENV} must be between 0 and {MAX_PORT}, got {port}")
    return port


class ViewerHandler(BaseHTTPRequestHandler):
    """The request handler of the viewer server.

    A request names a kind, an asset or an endpoint, never a path.
    """

    server_version = "ATURBViewer/1.0"
    protocol_version = "HTTP/1.1"
    _responded = False

    @property
    def viewer(self) -> "ViewerServer":
        """Return the viewer server that owns this handler."""
        return cast("ViewerServer", self.server)

    def version_string(self) -> str:
        """Return the server name without the version of the interpreter."""
        return self.server_version

    def log_message(self, fmt: str, *args) -> None:
        """Keep the request log quiet: the server is a local tool."""

    def do_GET(self) -> None:
        """Answer one read-only request.

        The active workspace is read under the state lock, so a reader never
        sees a workspace that a construct, an edit or a rollback is swapping
        on disk. The lock is held only for the read, never during a slow model
        call, so the current part stays inspectable while a build runs.
        """
        self._responded = False
        raw_path = urlsplit(self.path).path
        try:
            if _has_encoded_traversal(raw_path):
                self._send_json(404, {"error": ASSET_MISSING})
                return
            path = unquote(raw_path)
            with self.viewer._state_lock:
                routes.dispatch_get(self, path)
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except _DISCONNECT_ERRORS:
            self.close_connection = True
        except Exception:
            if not self._responded:
                self._send_json(
                    500, {"error": "the request could not be answered"})

    def do_POST(self) -> None:
        """Answer one mutating request.

        The generation, the edit, the approval, the rejection and the
        rollback endpoints exist. The local host and the local origin are
        checked before the body is read, so a request from another page never
        reaches a service. A refused request closes the connection, because
        its body is never read.
        """
        self._responded = False
        try:
            path = urlsplit(self.path).path
            routes.dispatch_post(self, path)
        except ApiError as exc:
            if exc.status == 413:
                self._drain_body()
            self.close_connection = True
            self._send_json(exc.status, {"error": exc.message})
        except _DISCONNECT_ERRORS:
            self.close_connection = True
        except Exception:
            if not self._responded:
                self._send_json(
                    500, {"error": "the request could not be answered"})

    def _drain_body(self) -> None:
        """Read and discard the request body so the client can read the reply.

        Only used for 413 refusals; a refused host or origin never reads the
        body. The drain is bounded in size and time so a client that declares
        a large length but sends nothing cannot stall the server.
        """
        raw = self.headers.get("Content-Length")
        try:
            remaining = int(raw.strip()) if raw else 0
        except (AttributeError, ValueError):
            remaining = 0
        remaining = min(remaining, 2 * 1024 * 1024)
        if remaining <= 0:
            return
        try:
            self.connection.settimeout(0.5)
            self.rfile.read(remaining)
        except OSError:
            pass
        finally:
            try:
                self.connection.settimeout(None)
            except OSError:
                pass

    def _serve_asset(self, name: str) -> None:
        """Serve one bundled browser asset by name."""
        found = self._resolve_asset(name)
        if found is None:
            self._send_json(404, {"error": ASSET_MISSING})
            return
        target, content_type = found
        try:
            body = target.read_bytes()
        except OSError:
            self._send_json(404, {"error": ASSET_MISSING})
            return
        self._send_bytes(200, body, content_type)

    def _resolve_asset(self, name: str) -> tuple[Path, str] | None:
        """Return the bundled asset of a name and its MIME type, or None.

        The name is one file name: a separator, a parent component, an unknown
        extension, a missing file and an escaping symbolic link are refused.
        """
        if not name or name in {".", ".."}:
            return None
        if "/" in name or "\\" in name or Path(name).name != name:
            return None
        content_type = MIME_TYPES.get(Path(name).suffix.lower())
        if content_type is None:
            return None
        root = self.viewer.static_dir.resolve(strict=False)
        target = (root / name).resolve(strict=False)
        if target == root or not target.is_relative_to(root):
            return None
        if not target.is_file():
            return None
        return target, content_type

    def _serve_mesh(self) -> None:
        """Serve the mesh of the exported STEP of the open workspace."""
        from clients.viewer.mesh import MeshError, tessellate_step

        try:
            step = resolve_artifact(self.viewer.workspace, "step_file")
        except ArtifactMissingError:
            self._send_json(
                404, {"error": "artifact 'step_file' is not available"})
            return
        except WorkspaceError:
            self._send_json(
                403, {"error": "artifact 'step_file' is not available"})
            return
        try:
            mesh = tessellate_step(step)
        except MeshError:
            self._send_json(
                422, {"error": "artifact 'step_file' cannot be meshed"})
            return
        self._send_json(200, mesh.to_dict())

    def _serve_file(self, kind: str) -> None:
        """Serve one declared artifact of the open workspace."""
        if kind not in DECLARED_ARTIFACT_KINDS:
            self._send_json(404, {"error": "unknown artifact kind"})
            return
        try:
            target = resolve_artifact(self.viewer.workspace, kind)
        except ArtifactMissingError:
            self._send_json(
                404, {"error": f"artifact '{kind}' is not available"})
            return
        except WorkspaceError:
            self._send_json(
                403, {"error": f"artifact '{kind}' is not available"})
            return
        try:
            body = target.read_bytes()
        except OSError:
            self._send_json(
                404, {"error": f"artifact '{kind}' is not available"})
            return
        self._send_bytes(
            200, body, "application/octet-stream",
            {"Content-Disposition":
             f'attachment; filename="{_download_name(target)}"'})

    def _serve_flat_pattern(self) -> None:
        """Serve the active flat-pattern DXF as an attachment, or answer 404."""
        try:
            target = resolve_flat_pattern(self.viewer.workspace)
            body = target.read_bytes()
        except (ArtifactMissingError, WorkspaceError, OSError):
            self._send_json(
                404, {"error": "flat-pattern DXF is not available"})
            return
        part_id = str(self.viewer.workspace.manifest.get("part_id", "part"))
        filename = _download_name(Path(f"{part_id}_flat.dxf"))
        self._send_bytes(
            200, body, "application/dxf",
            {"Content-Disposition": f'attachment; filename="{filename}"'})

    def _serve_pending_file(self, kind: str) -> None:
        """Serve one declared artifact of the pending revision."""
        root = Path(
            self.viewer.workspace.history_root or self.viewer.workspace.root)
        status, result = resolve_pending_artifact(root, kind)
        if status != 200 or not isinstance(result, Path):
            message = result if isinstance(
                result, str) else "pending artifact not available"
            self._send_json(status, {"error": message})
            return
        try:
            body = result.read_bytes()
        except OSError:
            self._send_json(
                404, {"error": f"pending artifact not available: {kind}"})
            return
        self._send_bytes(
            200, body, "application/octet-stream",
            {"Content-Disposition":
             f'attachment; filename="{_download_name(result)}"'})

    def _serve_render(self, view: str) -> None:
        """Serve one declared render of the active workspace."""
        status, result = resolve_render(
            self.viewer.workspace.manifest, self.viewer.workspace.root, view)
        self._send_render(status, result, view)

    def _serve_pending_render(self, view: str) -> None:
        """Serve one declared render of the pending revision."""
        root = Path(
            self.viewer.workspace.history_root or self.viewer.workspace.root)
        status, result = resolve_pending_render(root, view)
        self._send_render(status, result, view)

    def _send_render(self, status: int, result, view: str) -> None:
        """Answer a render request with the PNG bytes or a JSON error."""
        if status != 200 or not isinstance(result, Path):
            message = result if isinstance(
                result, str) else "render not available"
            self._send_json(status, {"error": message})
            return
        try:
            body = result.read_bytes()
        except OSError:
            self._send_json(404, {"error": f"render not available: {view}"})
            return
        self._send_bytes(200, body, "image/png")

    def _send_json(self, status: int, payload: dict) -> None:
        """Answer with a JSON body."""
        body = json.dumps(payload).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_bytes(self, status: int, body: bytes, content_type: str,
                    extra_headers: Mapping[str, str] | None = None) -> None:
        """Answer with a body of bytes."""
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self._responded = True
            self.wfile.write(body)
            self.wfile.flush()
        except _DISCONNECT_ERRORS:
            self.close_connection = True
            self._responded = True


class ViewerServer(ThreadingHTTPServer):
    """The loopback-only HTTP server of the viewer.

    It holds the open workspace, the directory of the bundled browser assets
    and the optional generation, edit, approval and rollback services. The
    workspace can be swapped while the server runs.
    """

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, workspace: LoadedWorkspace, port: int = DEFAULT_PORT,
                 static_dir: Path | None = None, host: str = LOOPBACK_HOST,
                 generate_handler: GenerateHandler | None = None,
                 edit_handler: EditHandler | None = None,
                 rollback_handler: RollbackHandler | None = None,
                 assembly_edit_service: assembly_edit_api.AssemblyEditService | None = None,
                 construct_handler: ConstructHandler | None = None,
                 trace_buffer: LiveTraceBuffer | None = None,
                 state_lock: threading.RLock | None = None,
                 spec_service=None,
                 job_manager: JobManager | None = None,
                 config_path: Path | None = None):
        """Bind the server to the loopback address."""
        self._state_lock = state_lock if state_lock is not None else threading.RLock()
        self.config_path = Path(
            config_path) if config_path is not None else None
        self.spec_service = spec_service
        self.workspace = workspace
        self.static_dir = Path(
            static_dir) if static_dir is not None else STATIC_DIR
        self.generate_handler = generate_handler
        self.edit_handler = edit_handler
        self.rollback_handler = rollback_handler
        self.approve_handler = service_method(edit_handler, "approve")
        self.reject_handler = service_method(edit_handler, "reject")
        self.assembly_edit_service = assembly_edit_service
        self.construct_handler = construct_handler
        if trace_buffer is None:
            trace_buffer = getattr(
                construct_handler, "_trace_buffer", None)
        if trace_buffer is None:
            trace_buffer = getattr(
                getattr(edit_handler, "__self__", None), "_trace_buffer", None)
        self.trace_buffer = trace_buffer or LiveTraceBuffer()
        self.job_manager = job_manager or JobManager(
            trace_buffer=self.trace_buffer)
        super().__init__((_check_loopback(host), port), ViewerHandler)

    def server_close(self) -> None:
        """Cancel any active job, then close the listening socket."""
        self.job_manager.shutdown()
        super().server_close()

    @property
    def url(self) -> str:
        """Return the loopback URL the server is bound to."""
        host, port = self.server_address[:2]
        return f"http://{host}:{port}/"

    @property
    def bound_port(self) -> int:
        """Return the port the server is bound to."""
        return int(self.server_address[1])

    def set_workspace(self, workspace: LoadedWorkspace) -> None:
        """Open another workspace without restarting the server."""
        with self._state_lock:
            self.workspace = workspace

    def handle_error(self, request, client_address) -> None:
        """Swallow a client disconnect; report every other failure."""
        if isinstance(sys.exc_info()[1], _DISCONNECT_ERRORS):
            return
        super().handle_error(request, client_address)


def create_server(
    workspace: LoadedWorkspace,
    port: int | None = None,
    static_dir: Path | None = None,
    host: str = LOOPBACK_HOST,
    generate_handler: GenerateHandler | None = None,
    edit_handler: EditHandler | None = None,
    rollback_handler: RollbackHandler | None = None,
    assembly_edit_service: assembly_edit_api.AssemblyEditService | None = None,
    construct_handler: ConstructHandler | None = None,
    trace_buffer: LiveTraceBuffer | None = None,
    state_lock: threading.RLock | None = None,
    spec_service=None,
    job_manager: JobManager | None = None,
    config_path: Path | None = None,
) -> ViewerServer:
    """Bind the viewer server to the loopback address and return it.

    The port comes from the argument, the environment or the operating system.
    """
    chosen = resolve_port() if port is None else port
    if chosen < 0 or chosen > MAX_PORT:
        raise ValueError(
            f"the port must be between 0 and {MAX_PORT}, got {chosen}")
    return ViewerServer(workspace, chosen, static_dir, host, generate_handler,
                        edit_handler, rollback_handler, assembly_edit_service,
                        construct_handler, trace_buffer, state_lock, spec_service,
                        job_manager, config_path)


def serve_in_thread(server: ViewerServer) -> threading.Thread:
    """Serve in a background thread and return the thread."""
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def _check_loopback(host: str) -> str:
    """Return the host when it is a loopback address, and refuse the rest."""
    if host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"the viewer binds to the loopback address only, got {host!r}")
    return host


def _has_encoded_traversal(raw_path: str) -> bool:
    """True when the raw path holds a percent-encoded dot or a separator."""
    lowered = raw_path.lower()
    return any(token in lowered for token in ENCODED_TRAVERSAL)


def _download_name(path: Path) -> str:
    """Return a safe download file name for an artifact."""
    name = path.name.replace('"', "_").replace("\\", "_")
    return name.replace("\r", "_").replace("\n", "_") or "artifact"

"""A thin loopback HTTP client of the ATURB viewer server.

The client talks to the server's JSON API over ``127.0.0.1`` and imports
nothing from ``aturb/`` or ``clients/viewer/``. It uses only the Python
standard library and a loopback-direct opener so Windows system proxies never
intercept the loopback address.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_TIMEOUT_S = 600.0  # starting default
CONSTRUCT_TIMEOUT_S = 900.0  # starting default
SPEC_READ_TIMEOUT_S = 600.0  # starting default


class AturbApiError(Exception):
    """An error returned by the ATURB server, or a connection failure."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class AturbClient:
    """A thin loopback HTTP client of the ATURB viewer server."""

    def __init__(self, port: int, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        if not isinstance(port, int) or isinstance(port, bool):
            raise ValueError(f"the port must be an integer, got {port!r}")
        if not 1 <= port <= 65535:
            raise ValueError(
                f"the port must be between 1 and 65535, got {port}")
        self.port = port
        self.timeout_s = timeout_s
        self.host = "127.0.0.1"
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))

    def _request_full(self, method: str, path: str, body: bytes | None = None,
                      timeout: float | None = None) -> tuple[int, dict, bytes]:
        url = f"http://{self.host}:{self.port}{path}"
        headers = {"Host": f"{self.host}:{self.port}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=timeout or self.timeout_s) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            message = _error_message(exc, raw)
            raise AturbApiError(exc.code, message) from None
        except (urllib.error.URLError, ConnectionRefusedError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError) or isinstance(exc, TimeoutError):
                raise AturbApiError(
                    0, f"the ATURB server timed out on port {self.port}") from None
            raise AturbApiError(
                0, f"the ATURB server is not running on port {self.port}") from None

    def _request(self, method: str, path: str, body: bytes | None = None) -> tuple[int, bytes]:
        status, _, body = self._request_full(method, path, body)
        return status, body

    def _get_json(self, path: str) -> dict:
        _, body = self._request("GET", path)
        return json.loads(body)

    def _post_json(self, path: str, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        _, _, body = self._request_full("POST", path, body)
        return json.loads(body)

    def _post_json_timeout(self, path: str, payload: dict, timeout: float) -> dict:
        body = json.dumps(payload).encode("utf-8")
        _, _, body = self._request_full("POST", path, body, timeout)
        return json.loads(body)

    def get_manifest(self) -> dict:
        """Return the manifest of the active revision."""
        return self._get_json("/api/manifest")

    def get_history(self) -> dict:
        """Return the revision history of the workspace."""
        return self._get_json("/api/history")

    def fetch_trace(self, after: int = 0, include_prompts: bool = True) -> dict:
        """Return live or persisted execution events without writing anything."""
        after = max(0, int(after))
        include = "1" if include_prompts else "0"
        return self._get_json(f"/api/trace?after={after}&include_prompts={include}")

    def download(self, kind: str, dest: Path) -> Path:
        """Download one declared artifact to ``dest`` and return the path."""
        return self._download(kind, dest, "/api/files/")

    def download_pending(self, kind: str, dest: Path) -> Path:
        """Download one declared artifact of the pending revision."""
        return self._download(kind, dest, "/api/pending/files/")

    def download_render(self, view: str, dest: Path,
                        pending: bool = False) -> Path:
        """Download one declared render view to ``dest`` and return the path.

        The active workspace is asked by default; the pending revision is
        asked when ``pending`` is true. The view is a name the server
        declared, never a path.
        """
        prefix = "/api/pending/renders/" if pending else "/api/renders/"
        return self._download(view, dest, prefix, "render view")

    def _download(self, kind: str, dest: Path, prefix: str,
                  label: str = "artifact kind") -> Path:
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError(f"the {label} is empty")
        if "/" in kind or ".." in kind:
            raise ValueError(
                f"the {label} is not a safe token: {kind!r}")
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        _, body = self._request("GET", f"{prefix}{kind}")
        dest.write_bytes(body)
        return dest

    def edit(self, instruction: str) -> dict:
        """Edit the active revision with the given instruction."""
        return self._post_json("/api/edit", {"instruction": instruction})

    def approve(self, revision_id: str) -> dict:
        """Approve the pending revision."""
        return self._post_json("/api/approve", {"revision_id": revision_id})

    def reject(self, revision_id: str) -> dict:
        """Reject the pending revision."""
        return self._post_json("/api/reject", {"revision_id": revision_id})

    def rollback(self, revision_id: str) -> dict:
        """Make a verified revision the active one."""
        return self._post_json("/api/rollback", {"revision_id": revision_id})

    def generate(self, requirement: str) -> dict:
        """Generate a new part from a requirement."""
        return self._post_json("/api/generate", {"requirement": requirement})

    def list_jobs(self) -> dict:
        """Return the active job and the recent jobs of the server."""
        return self._get_json("/api/jobs")

    def start_job(self, kind: str, payload: dict | None = None) -> dict:
        """Start one background job of the given kind and return its snapshot."""
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("the job kind is empty")
        body = dict(payload or {})
        body["kind"] = kind.strip()
        return self._post_json("/api/jobs/start", body)

    def get_job(self, job_id: str, *, after: int = 0,
                include_prompts: bool = True) -> dict:
        """Return one job snapshot, optionally after a trace sequence number."""
        job_id = _validate_job_id(job_id)
        after = max(0, int(after))
        include = "1" if include_prompts else "0"
        return self._get_json(
            f"/api/jobs/{job_id}?after={after}&include_prompts={include}")

    def cancel_job(self, job_id: str,
                   reason: str = "cancelled by user") -> dict:
        """Request the cooperative cancellation of one queued or running job."""
        job_id = _validate_job_id(job_id)
        return self._post_json(f"/api/jobs/{job_id}/cancel", {"reason": reason})

    def construct_part(self, prompt: str | None = None, *, max_steps: int | None = None,
                       plan_only: bool = False, use_confirmed_spec: bool = False) -> dict:
        """Construct from a prompt or from the confirmed workspace spec."""
        payload: dict = {}
        if prompt is not None:
            payload["prompt"] = prompt
        if use_confirmed_spec:
            payload["use_confirmed_spec"] = True
        if max_steps is not None:
            payload["max_steps"] = max_steps
        if plan_only:
            payload["plan_only"] = True
        return self._post_json_timeout("/api/construct", payload, CONSTRUCT_TIMEOUT_S)

    def fetch_spec(self) -> dict:
        """Return the current drawing spec without changing the workspace."""
        return self._get_json("/api/spec")

    def read_drawing(self, path: Path) -> dict:
        """Upload one drawing for vision reading on the server."""
        path = Path(path)
        payload = {"filename": path.name, "media_type": _drawing_media_type(path),
                   "data_b64": base64.b64encode(path.read_bytes()).decode("ascii")}
        return self._post_json_timeout("/api/spec/read", payload, SPEC_READ_TIMEOUT_S)

    def confirm_spec(self, overrides=None, answers=None, allow_unresolved=False) -> dict:
        """Apply human overrides and answers to the workspace drawing spec."""
        payload = {"overrides": overrides or {}, "answers": answers or {},
                   "allow_unresolved": bool(allow_unresolved)}
        return self._post_json("/api/spec/confirm", payload)

    def fetch_flat_pattern_dxf(self) -> tuple[bytes, str]:
        """Fetch the flat-pattern DXF; return (bytes, sanitized filename)."""
        status, headers, body = self._request_full(
            "GET", "/api/flat-pattern/dxf")
        if status != 200:
            raise AturbApiError(status, "flat-pattern DXF is not available")
        disposition = headers.get("Content-Disposition", "")
        return body, _filename_from_disposition(disposition)


def _validate_job_id(job_id: str) -> str:
    """Return the job id when it is a safe single token, or raise ValueError."""
    if not isinstance(job_id, str) or not job_id.strip():
        raise ValueError("the job id is empty")
    for token in ("/", "\\", "?", "#", ".."):
        if token in job_id:
            raise ValueError(f"the job id is not a safe token: {job_id!r}")
    return job_id


def _drawing_media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "application/pdf"
    if suffix in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suffix == ".png":
        return "image/png"
    raise ValueError("drawing must be a PNG, JPEG or PDF file")


def _filename_from_disposition(disposition: str) -> str:
    """Extract a safe basename from a Content-Disposition header."""
    if not disposition:
        return "flat_pattern.dxf"
    for part in disposition.split(";"):
        part = part.strip()
        if part.lower().startswith("filename="):
            name = part[len("filename="):].strip().strip('"').strip("'")
            name = Path(name).name
            return name or "flat_pattern.dxf"
    return "flat_pattern.dxf"


def _error_message(exc: urllib.error.HTTPError, raw: bytes) -> str:
    """Return the server's error message, or a fallback."""
    try:
        payload = json.loads(raw)
        message = payload.get("error")
        if isinstance(message, str) and message.strip():
            return message
    except (ValueError, UnicodeDecodeError):
        pass
    reason = getattr(exc, "reason", None)
    if reason:
        return str(reason)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return f"HTTP {exc.code}"

from __future__ import annotations

import base64
import binascii
import os
import tempfile
import threading
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from aturb.agent.config import has_explicit_vision_config, reader_settings
from aturb.agent.spec import (
    confirm_spec,
    load_spec,
    render_spec_markdown,
    save_spec,
    spec_to_requirement,
)
from aturb.agent.spec_check import check_spec_consistency, verify_result_manifest
from aturb.agent.spec_read import read_drawing as run_drawing_read
from aturb.agent.trace import TraceRecorder
from aturb.config import load_config
from clients.viewer.generate_api import validate_local_request
from clients.viewer.http_utils import ApiError, read_json_object, sanitize_message
from clients.viewer.trace_state import run_traced

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # starting default
SPEC_READ_MAX_BODY_BYTES = 15 * 1024 * 1024  # starting default
ALLOWED_MEDIA = {"image/png": {".png"}, "image/jpeg": {".jpg", ".jpeg"},
                 "application/pdf": {".pdf"}}


def _require(condition, message: str, status: int = 400) -> None:
    if not condition:
        raise ApiError(status, message)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(handle, "wb") as stream:
        stream.write(data)
    os.replace(name, path)


def _validate_upload(body: dict) -> tuple[str, str, bytes]:
    raw = body.get("filename")
    media = body.get("media_type")
    encoded = body.get("data_b64")
    _require(isinstance(raw, str) and bool(raw.strip()),
             "the drawing filename is missing")
    raw = raw.strip()
    _require(not ("/" in raw or "\\" in raw or ".." in PurePosixPath(raw.replace("\\", "/")).parts),
             "the drawing filename must be a basename without traversal")
    safe = PurePosixPath(raw.replace("\\", "/")).name.strip()
    _require(bool(safe) and safe not in {
             ".", ".."}, "the drawing filename is not usable")
    _require(media in ALLOWED_MEDIA,
             "the drawing media type must be PNG, JPEG or PDF")
    _require(isinstance(encoded, str) and bool(
        encoded), "the drawing data_b64 is missing")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ApiError(
            400, "the drawing data_b64 is not valid base64") from None
    _require(len(data) <= MAX_UPLOAD_BYTES,
             "the decoded drawing exceeds the 10 MB upload cap")
    suffix = Path(safe).suffix.lower()
    _require(not suffix or suffix in ALLOWED_MEDIA[media],
             "the drawing filename extension does not match its media type")
    return safe + ("" if suffix else sorted(ALLOWED_MEDIA[media])[0]), media, data


def spec_check_dicts(spec, result_path: Path) -> list[dict]:
    try:
        return [asdict(result) for result in verify_result_manifest(spec, result_path)]
    except Exception as exc:
        return [{"name": "spec_checks", "passed": False,
                 "expected": "valid result.toml", "actual": str(exc)}]


def spec_payload(workspace) -> dict:
    root = Path(workspace.history_root or workspace.root)
    if not (root / "spec.toml").is_file():
        return {"present": False}
    try:
        spec = load_spec(root / "spec.toml")
    except (OSError, ValueError):
        raise ApiError(422, "the drawing spec could not be read") from None
    payload = {"present": True, "spec": asdict(spec), "markdown": render_spec_markdown(spec),
               "issues": [asdict(issue) for issue in check_spec_consistency(spec)],
               "spec_checks": []}
    if spec.status == "confirmed" and (root / "result.toml").is_file():
        payload["spec_checks"] = spec_check_dicts(spec, root / "result.toml")
    return payload


def _load_spec_400(root: Path):
    try:
        return load_spec(Path(root) / "spec.toml")
    except FileNotFoundError:
        raise ApiError(400, "no drawing spec in the workspace") from None
    except (OSError, ValueError) as exc:
        raise ApiError(400, sanitize_message(str(exc), None)) from None


def confirmed_spec_requirement(root: Path):
    spec = _load_spec_400(Path(root))
    _require(spec.status == "confirmed",
             "the drawing spec is not confirmed; run aturb spec confirm first")
    return spec_to_requirement(spec), spec


class SpecService:
    def __init__(self, *, lock=None, state_lock=None, trace_buffer=None,
                 config_path: Path | None = None, config_loader=load_config,
                 client_factory=None) -> None:
        self._lock = lock if lock is not None else threading.Lock()
        self._state_lock = state_lock if state_lock is not None else threading.RLock()
        self._trace_buffer = trace_buffer
        self._config_path = Path(
            config_path) if config_path is not None else None
        self._config_loader = config_loader
        self._client_factory = client_factory

    def _client_and_settings(self, cfg: dict):
        settings = reader_settings(cfg)
        if self._client_factory is not None:
            return settings, self._client_factory(settings)
        _require(has_explicit_vision_config(cfg),
                 "spec read requires explicit [agent.vision] configuration; "
                 "set [agent.vision] model/provider/base_url or inject a vision client")
        from aturb.agent.model import reader_client_from_config
        return settings, reader_client_from_config(cfg)

    get_spec = staticmethod(spec_payload)

    def read_drawing_upload(self, workspace, body: dict) -> dict:
        safe_name, _, data = _validate_upload(body)
        try:
            cfg = load_config(
                self._config_path) if self._config_path is not None else self._config_loader()
            settings, client = self._client_and_settings(cfg)
        except Exception:
            raise ApiError(
                400, "the vision configuration is invalid") from None
        _require(self._lock.acquire(blocking=False),
                 "another construction or edit is already running", 409)
        try:
            root = Path(workspace.history_root or workspace.root)
            with self._state_lock:
                _atomic_write_bytes(root / "drawings" / safe_name, data)
            result = run_drawing_read(root / "drawings" / safe_name, root, client=client,
                                      settings=settings, trace=TraceRecorder(root))
            _require(result.status == "ok",
                     result.error or "the drawing could not be read", 422)
            return {**self.get_spec(workspace), "status": "ok"}
        finally:
            self._lock.release()

    def confirm(self, workspace, body: dict) -> dict:
        overrides = body.get("overrides", {})
        answers = body.get("answers", {})
        allow = body.get("allow_unresolved", False)
        _require(isinstance(overrides, dict) and all(
            isinstance(key, str) and isinstance(value, str) for key, value in overrides.items()),
            "overrides must be a string-to-string object")
        _require(isinstance(answers, dict) and all(
            isinstance(key, str) and isinstance(value, str) for key, value in answers.items()),
            "answers must be a string-to-string object")
        _require(isinstance(allow, bool), "allow_unresolved must be a boolean")
        _require(self._lock.acquire(blocking=False),
                 "another construction or edit is already running", 409)
        try:
            root = Path(workspace.history_root or workspace.root)
            spec = _load_spec_400(root)
            try:
                confirmed = confirm_spec(spec, overrides=overrides, answers=answers,
                                         allow_unresolved=allow)
            except ValueError as exc:
                raise ApiError(400, str(exc)) from None
            with self._state_lock:
                save_spec(confirmed, root)
            return self.get_spec(workspace)
        finally:
            self._lock.release()


def _read_request(headers, rfile, bound_port: int, max_bytes: int | None = None) -> dict:
    reason = validate_local_request(headers.get(
        "Host"), headers.get("Origin"), bound_port)
    if reason is not None:
        raise ApiError(403, reason)
    return (read_json_object(headers, rfile) if max_bytes is None
            else read_json_object(headers, rfile, max_bytes))


def get_spec(handler) -> None:
    handler._send_json(200, spec_payload(handler.viewer.workspace))


def _post_read(handler) -> None:
    service = getattr(handler.viewer, "spec_service", None)
    _require(service is not None, "spec service is not available", 503)
    body = _read_request(handler.headers, handler.rfile, handler.viewer.bound_port,
                         SPEC_READ_MAX_BODY_BYTES)
    payload = run_traced(handler.viewer, lambda: service.read_drawing_upload(
        handler.viewer.workspace, body))
    handler._send_json(200, payload)


def _post_confirm(handler) -> None:
    service = getattr(handler.viewer, "spec_service", None)
    _require(service is not None, "spec service is not available", 503)
    body = _read_request(handler.headers, handler.rfile,
                         handler.viewer.bound_port)
    handler._send_json(200, service.confirm(handler.viewer.workspace, body))


def dispatch_post(handler, path: str) -> None:
    if path == "/api/spec/read":
        return _post_read(handler)
    if path == "/api/spec/confirm":
        return _post_confirm(handler)
    raise ApiError(404, "unknown endpoint")

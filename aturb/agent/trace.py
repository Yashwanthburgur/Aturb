from __future__ import annotations

import json
import re
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from aturb.agent.cancel import check_cancelled

PROMPT_LIMIT = 24_000  # starting default
_SECRET_KEY = re.compile(
    r"api[_-]?key|authorization|password|secret|credential|(?:access|refresh)[_-]?token", re.I)
_BEARER = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_DATA_URL = re.compile(
    r"data:([\w.+-]+/[\w.+-]+);base64,([A-Za-z0-9+/=\r\n]+)")
_BASE64 = re.compile(
    r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{128,}={0,2}(?![A-Za-z0-9+/=])")
_OBSERVER: ContextVar = ContextVar("aturb_trace_observer", default=None)


@dataclass(frozen=True)
class TraceEvent:
    seq: int
    ts: str
    run_id: str
    phase: str
    kind: str
    title: str
    status: str
    duration_ms: int | None = None
    step_index: int | None = None
    attempt: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "payload": redact_payload(self.payload)}


def _byte_count(encoded: str) -> int:
    compact = re.sub(r"\s", "", encoded)
    return max(0, len(compact) * 3 // 4 - compact.count("="))


def _binary_meta(media_type: str, count: int, label: str = "") -> dict[str, Any]:
    return {"media_type": media_type or "application/octet-stream",
            "bytes": int(count), "label": str(label or "")}


def _redact_text(text: str) -> str:
    return _BASE64.sub("<redacted-binary>", _BEARER.sub(
        "Bearer <redacted>", _DATA_URL.sub(lambda match: json.dumps(_binary_meta(
            match.group(1), _byte_count(match.group(2)), "data_url"),
            separators=(",", ":")), text)))


def redact_payload(value: Any, key: str = "") -> Any:
    if _SECRET_KEY.search(key):
        return "<redacted>"
    if isinstance(value, bytes):
        return _binary_meta("application/octet-stream", len(value), key)
    if isinstance(value, dict):
        media_type = str(value.get("media_type") or "")
        label = str(value.get("label") or key or "")
        result = {}
        for name, item in value.items():
            name = str(name)
            if _SECRET_KEY.search(name):
                result[name] = "<redacted>"
            elif name in {"data", "image_data", "base64"} and isinstance(item, bytes):
                result[name] = _binary_meta(media_type, len(item), label)
            elif isinstance(item, str) and (item.startswith("data:") or (
                    name in {"data", "image_data", "base64"} or
                    name == "image_url" and _BASE64.fullmatch(item))):
                match = _DATA_URL.fullmatch(item)
                result[name] = (_binary_meta(
                    match.group(1), _byte_count(match.group(2)), label) if match else
                    _binary_meta(media_type, _byte_count(item), label))
            else:
                result[name] = redact_payload(item, name)
        return result
    if isinstance(value, (list, tuple)):
        return [redact_payload(item, key) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _redact_text(str(value))


class TraceRecorder:
    def __init__(self, workspace: Path | None = None, *,
                 observer: Callable[[dict], None] | None = None, run_id: str | None = None):
        self.path = None if workspace is None else Path(
            workspace) / "trace.jsonl"
        self.run_id = run_id or uuid.uuid4().hex
        self._observer = observer if observer is not None else _OBSERVER.get()
        self._lock = threading.Lock()
        self._seq = self._depth = 0

    def record(self, phase: str, kind: str, title: str, status: str = "ok", *,
               duration_ms=None, step_index=None, attempt=None, payload=None) -> TraceEvent:
        with self._lock:
            self._seq += 1
            stamp = datetime.now(
                timezone.utc).isoformat().replace("+00:00", "Z")
            event = TraceEvent(self._seq, stamp, self.run_id, phase, kind, title,
                               status, duration_ms, step_index, attempt, dict(payload or {}))
            data = event.to_dict()
            if self.path is not None:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                        handle.write(json.dumps(
                            data, ensure_ascii=False, separators=(",", ":")) + "\n")
                        handle.flush()
                except OSError:
                    pass
        self._observer and self._observer(data)
        return event

    @contextmanager
    def run(self, title: str, payload: dict | None = None):
        root = self._depth == 0
        self._depth += 1
        scope = {"status": "ok", "title": "Run complete", "payload": {}}
        if root:
            self.record("system", "run_start", title,
                        "running", payload=payload)
        try:
            yield scope
        except Exception:
            if root:
                self.record("system", "run_done", "Run failed", "error")
            raise
        else:
            if root:
                self.record("system", "run_done", scope["title"], scope["status"],
                            payload=scope["payload"])
        finally:
            self._depth -= 1


class NullTraceRecorder(TraceRecorder):
    def record(self, *args, **kwargs) -> None:
        return None


@contextmanager
def trace_observer(observer: Callable[[dict], None]):
    token = _OBSERVER.set(observer)
    try:
        yield
    finally:
        _OBSERVER.reset(token)


class TracedModelClient:
    def __init__(self, client, trace: TraceRecorder, *, phase: str, role: str = "coder",
                 settings: dict | None = None, step_index: int | None = None) -> None:
        self._client, self._trace = client, trace
        self._phase, self._role = phase, role
        self._settings = settings or {}
        self._step_index, self._attempt = step_index, 0

    def _clean(self, text: str) -> str:
        for secret in (*getattr(self._client, "_secrets", ()),
                       getattr(self._client, "api_key", "")):
            if secret:
                text = text.replace(str(secret), "<redacted>")
        return text

    def complete(self, request):
        check_cancelled()
        attempt = self._attempt = self._attempt + 1
        prompt = self._clean(request.prompt)
        images = [{"media_type": image.media_type, "bytes": len(image.data),
                   "label": image.label} for image in request.images]
        payload = {
            "role": self._role, "model": request.model, "prompt_chars": len(request.prompt),
            "prompt_text": prompt if len(prompt) <= PROMPT_LIMIT else
            prompt[:PROMPT_LIMIT] + "\n…[truncated]", "image_count": len(images),
            "images_meta": images, "estimated_input_tokens": (len(request.prompt) + 3) // 4 +
            len(images),
        }
        title = f"LLM {self._role} call (attempt {attempt})"
        details = {"step_index": self._step_index, "attempt": attempt}
        self._trace.record(self._phase, "llm_request", title, "running",
                           payload=payload, **details)
        started = time.perf_counter()
        try:
            response = self._client.complete(request)
        except Exception as exc:
            self._trace.record(
                self._phase, "llm_response", title, "error",
                duration_ms=int((time.perf_counter() - started) * 1000),
                payload={"error_summary": self._clean(str(exc)), "response_chars": 0}, **details)
            raise
        text = self._clean(response.text)
        cost = ((response.input_tokens * float(self._settings.get(
            "input_price_per_mtok", 0.0)) + response.output_tokens * float(
                self._settings.get("output_price_per_mtok", 0.0))) / 1_000_000)
        self._trace.record(
            self._phase, "llm_response", title, "ok",
            duration_ms=int((time.perf_counter() - started) * 1000), **details, payload={
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens, "cost_usd": cost,
                "response_preview": text, "response_chars": len(response.text),
                "content_chars": len(response.text),
                "reasoning_chars": int(getattr(response, "reasoning_chars", 0) or 0),
                "stop_reason": str(getattr(response, "stop_reason", "") or ""),
            })
        check_cancelled()
        return response


def read_trace(path: Path, *, after_seq: int = 0, include_prompts: bool = True) -> dict:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {"events": [], "latest_seq": 0, "run_id": None}
    events, run_id = [], None
    for line in lines:
        try:
            event = json.loads(line)
            int(event.get("seq", 0)) if isinstance(event, dict) else 0
        except (ValueError, TypeError):
            continue
        run_id = event.get("run_id") or run_id
        event = redact_payload(event)
        if not include_prompts and isinstance(event.get("payload"), dict):
            for key in ("prompt_text", "response_preview"):
                event["payload"].pop(key, None)
        events.append(event)
    events = [event for event in events if event.get("run_id") == run_id]
    latest = max((int(event.get("seq", 0)) for event in events), default=0)
    events = [event for event in events if int(
        event.get("seq", 0)) > after_seq]
    return {"events": events, "latest_seq": latest, "run_id": run_id}

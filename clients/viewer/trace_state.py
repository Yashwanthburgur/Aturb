"""Thread-safe in-flight trace state shared by the viewer services."""
from __future__ import annotations

import copy
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from aturb.agent.trace import read_trace, redact_payload, trace_observer
from clients.viewer.generate_api import ApiError, validate_local_request


class LiveTraceBuffer:
    """Hold only the current run; persisted traces remain in the workspace."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[dict] = []
        self._latest_seq = 0
        self._run_id = None
        self._in_progress = False

    @property
    def in_progress(self) -> bool:
        with self._lock:
            return self._in_progress

    def start_run(self) -> None:
        with self._lock:
            self._events = []
            self._latest_seq = 0
            self._run_id = None
            self._in_progress = True

    def append(self, event) -> None:
        data = event.to_dict() if hasattr(event, "to_dict") else dict(event)
        data = redact_payload(data)
        seq = int(data.get("seq", 0))
        with self._lock:
            if seq <= self._latest_seq:
                return
            self._events.append(data)
            self._latest_seq = seq
            self._run_id = data.get("run_id") or self._run_id

    def finish_run(self) -> None:
        with self._lock:
            self._in_progress = False

    @contextmanager
    def activate(self):
        """Publish recorders created on this request thread until it finishes."""
        self.start_run()
        with trace_observer(self.append):
            try:
                yield
            finally:
                self.finish_run()

    def snapshot(self, after_seq: int = 0, include_prompts: bool = True) -> dict:
        with self._lock:
            events = copy.deepcopy(self._events)
            latest = self._latest_seq
            run_id = self._run_id
            active = self._in_progress
        events = [event for event in events if int(
            event.get("seq", 0)) > after_seq]
        if not include_prompts:
            for event in events:
                payload = event.get("payload")
                if isinstance(payload, dict):
                    payload.pop("prompt_text", None)
                    payload.pop("response_preview", None)
        return {"events": events, "latest_seq": latest, "run_id": run_id,
                "in_progress": active}


def run_traced(viewer, function, *args):
    """Run one mutating endpoint while publishing its in-flight events."""
    with viewer.trace_buffer.activate():
        return function(*args)


def trace_response(handler) -> None:
    """Answer the read-only trace endpoint from live state or existing JSONL."""
    viewer = handler.viewer
    reason = validate_local_request(
        handler.headers.get("Host"), handler.headers.get("Origin"), viewer.bound_port)
    if reason is not None:
        raise ApiError(403, reason)
    query = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
    try:
        after = int(query.get("after", ["0"])[0])
        include = query.get("include_prompts", ["1"])[0]
        if after < 0 or include not in {"0", "1"}:
            raise ValueError
    except ValueError:
        raise ApiError(400, "invalid trace query") from None
    payload = viewer.trace_buffer.snapshot(after, include == "1")
    if not payload["in_progress"]:
        root = Path(viewer.workspace.history_root or viewer.workspace.root)
        payload = read_trace(root / "trace.jsonl", after_seq=after,
                             include_prompts=include == "1")
        payload["in_progress"] = False
    handler._send_json(200, payload)

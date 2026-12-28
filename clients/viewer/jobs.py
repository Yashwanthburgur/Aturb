"""Single-slot background job manager for long-running viewer operations.

Runs one mutating CAD agent workflow at a time on a daemon worker thread,
forwards trace events to both the job snapshot and ``LiveTraceBuffer``,
enforces cooperative cancellation via ``CancellationToken``, and persists
terminal job summaries under ``<workspace>/jobs/<job_id>.json``.
"""

from __future__ import annotations

import copy
import json
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aturb.agent.cancel import (
    CancellationToken,
    JobCancelledError,
    cancellation_scope,
)
from aturb.agent.trace import redact_payload, trace_observer

TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


class JobBusyError(RuntimeError):
    """Raised when a job is already queued or running in the single slot."""

    def __init__(self, active_job_id: str) -> None:
        self.active_job_id = active_job_id
        super().__init__(f"another job is already running: {active_job_id}")


class JobNotFoundError(KeyError):
    """Raised when a requested job ID is unknown."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        super().__init__(f"unknown job: {job_id}")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class _JobEntry:
    job_id: str
    kind: str
    token: CancellationToken
    created_at: str
    status: str = "queued"
    started_at: str | None = None
    finished_at: str | None = None
    cancel_requested: bool = False
    cancel_reason: str = ""
    stage: str = ""
    latest_seq: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    result: Any = None
    error: str = ""
    error_status: int | None = None
    done: threading.Event = field(default_factory=threading.Event)


class JobManager:
    """Single-slot background job coordinator with live trace streaming."""

    def __init__(self, trace_buffer=None) -> None:
        self._lock = threading.Lock()
        self._trace_buffer = trace_buffer
        self._jobs: dict[str, _JobEntry] = {}
        self._order: list[str] = []
        self._active_id: str | None = None

    def start(self, kind: str, target: Callable[[], Any], *,
              persist_dir: Path | None = None) -> dict[str, Any]:
        """Start one background job if the single slot is idle."""
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        entry = _JobEntry(job_id=job_id, kind=kind,
                          token=CancellationToken(), created_at=_utc_now())
        with self._lock:
            if self._active_id is not None:
                active = self._jobs.get(self._active_id)
                if active is not None and active.status not in TERMINAL_STATUSES:
                    raise JobBusyError(active.job_id)
            self._jobs[job_id] = entry
            self._order.append(job_id)
            self._active_id = job_id
            snapshot = self._snapshot_locked(
                entry, after_seq=0, include_prompts=True)

        worker = threading.Thread(
            target=self._run_job,
            args=(entry, target, persist_dir),
            name=f"aturb-{job_id}",
            daemon=True,
        )
        worker.start()
        return snapshot

    def get(
        self,
        job_id: str,
        *,
        after_seq: int = 0,
        include_prompts: bool = True,
    ) -> dict[str, Any]:
        """Return the current state and incremental trace events of one job."""
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:
                raise JobNotFoundError(job_id)
            return self._snapshot_locked(
                entry, after_seq=after_seq, include_prompts=include_prompts,
            )

    def active(self) -> dict[str, Any] | None:
        """Return the currently running/queued job summary, or None if idle."""
        with self._lock:
            if self._active_id is None:
                return None
            entry = self._jobs.get(self._active_id)
            if entry is None or entry.status in TERMINAL_STATUSES:
                return None
            return self._summary_locked(entry)

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent job summaries, newest first."""
        with self._lock:
            ids = list(reversed(self._order))[: max(0, limit)]
            return [self._summary_locked(self._jobs[jid]) for jid in ids]

    def cancel(
        self, job_id: str, reason: str = "cancelled by user",
    ) -> dict[str, Any]:
        """Request cooperative cancellation for a queued or running job."""
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:
                raise JobNotFoundError(job_id)
            if entry.status not in TERMINAL_STATUSES:
                entry.cancel_requested = True
                entry.cancel_reason = reason.strip() or "cancelled by user"
                entry.token.cancel(entry.cancel_reason)
            return self._snapshot_locked(entry, after_seq=0, include_prompts=True)

    def wait(self, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
        """Wait for a job to reach a terminal state and return its snapshot."""
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:
                raise JobNotFoundError(job_id)
            done = entry.done
        done.wait(timeout)
        return self.get(job_id)

    def shutdown(self, timeout: float = 2.0) -> None:
        """Cancel any active job and wait briefly for clean worker exit."""
        done: threading.Event | None = None
        with self._lock:
            if self._active_id is not None:
                entry = self._jobs.get(self._active_id)
                if entry is not None and entry.status not in TERMINAL_STATUSES:
                    entry.cancel_requested = True
                    entry.cancel_reason = "server shutting down"
                    entry.token.cancel(entry.cancel_reason)
                    done = entry.done
        if done is not None:
            done.wait(timeout)

    def _run_job(
        self,
        entry: _JobEntry,
        target: Callable[[], Any],
        persist_dir: Path | None,
    ) -> None:
        with self._lock:
            entry.status = "running"
            entry.started_at = _utc_now()

        if self._trace_buffer is not None:
            self._trace_buffer.start_run()

        def on_event(event: Any) -> None:
            raw = event.to_dict() if hasattr(event, "to_dict") else dict(event)
            data = redact_payload(raw)
            with self._lock:
                raw_seq = int(data.get("seq", 0))
                seq = raw_seq if raw_seq > entry.latest_seq else entry.latest_seq + 1
                data["seq"] = seq
                entry.latest_seq = seq
                entry.events.append(data)
                title = str(data.get("title") or data.get(
                    "phase") or "").strip()
                if title:
                    entry.stage = title
            if self._trace_buffer is not None:
                self._trace_buffer.append(data)

        try:
            with cancellation_scope(entry.token), trace_observer(on_event):
                entry.token.check()
                outcome = target()
                entry.token.check()
            with self._lock:
                entry.status = "succeeded"
                entry.result = outcome
        except JobCancelledError as exc:
            with self._lock:
                entry.status = "cancelled"
                entry.error = str(
                    exc) or entry.token.reason or "cancelled by user"
        except Exception as exc:
            with self._lock:
                if entry.token.is_cancelled:
                    entry.status = "cancelled"
                    entry.error = entry.token.reason or str(exc)
                else:
                    entry.status = "failed"
                    entry.error = str(getattr(exc, "message", None) or exc)
                    status_code = getattr(exc, "status", None)
                    entry.error_status = (
                        int(status_code) if isinstance(
                            status_code, int) else 500
                    )
        finally:
            with self._lock:
                entry.finished_at = _utc_now()
                if self._active_id == entry.job_id:
                    self._active_id = None
                record = self._snapshot_locked(
                    entry, after_seq=0, include_prompts=False)
            if self._trace_buffer is not None:
                self._trace_buffer.finish_run()
            if persist_dir is not None:
                self._persist_job(persist_dir, entry.job_id, record)
            entry.done.set()

    def _summary_locked(self, entry: _JobEntry) -> dict[str, Any]:
        return {
            "job_id": entry.job_id,
            "kind": entry.kind,
            "status": entry.status,
            "created_at": entry.created_at,
            "started_at": entry.started_at,
            "finished_at": entry.finished_at,
            "cancel_requested": entry.cancel_requested,
            "stage": entry.stage,
            "latest_seq": entry.latest_seq,
            "error": entry.error,
            "error_status": entry.error_status,
        }

    def _snapshot_locked(
        self,
        entry: _JobEntry,
        *,
        after_seq: int,
        include_prompts: bool,
    ) -> dict[str, Any]:
        events = [
            copy.deepcopy(ev)
            for ev in entry.events
            if int(ev.get("seq", 0)) > after_seq
        ]
        if not include_prompts:
            for ev in events:
                payload = ev.get("payload")
                if isinstance(payload, dict):
                    payload.pop("prompt_text", None)
                    payload.pop("response_preview", None)
        snap = self._summary_locked(entry)
        snap["result"] = copy.deepcopy(entry.result)
        snap["events"] = events
        return snap

    @staticmethod
    def _persist_job(persist_dir: Path, job_id: str, record: dict[str, Any]) -> None:
        try:
            jobs_dir = Path(persist_dir) / "jobs"
            jobs_dir.mkdir(parents=True, exist_ok=True)
            target = jobs_dir / f"{job_id}.json"
            target.write_text(json.dumps(record, indent=2,
                              default=str), encoding="utf-8")
        except OSError:
            pass

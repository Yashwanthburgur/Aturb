"""Unit tests for single-slot background JobManager (P25-02)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from aturb.agent.cancel import check_cancelled
from aturb.agent.trace import TraceRecorder
from clients.viewer.jobs import JobBusyError, JobManager, JobNotFoundError
from clients.viewer.trace_state import LiveTraceBuffer


class _HttpLikeError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        self.message = message
        super().__init__(message)


def test_job_runs_to_success_captures_trace_and_persists_json(tmp_path: Path):
    trace_buffer = LiveTraceBuffer()
    manager = JobManager(trace_buffer=trace_buffer)

    def work():
        rec = TraceRecorder(tmp_path)
        rec.record(
            "generate", "model_call", "Drafting part",
            payload={"prompt_text": "secret prompt", "step": 1},
        )
        rec.record("generate", "build", "Building STEP")
        return {"revision": "r0002", "ok": True}

    started = manager.start("generate", work, persist_dir=tmp_path)
    done = manager.wait(started["job_id"], timeout=5.0)

    assert done["status"] == "succeeded"
    assert done["result"] == {"revision": "r0002", "ok": True}
    assert done["latest_seq"] == 2
    assert done["stage"] == "Building STEP"
    assert len(done["events"]) == 2
    assert manager.active() is None

    delta = manager.get(started["job_id"], after_seq=1, include_prompts=False)
    assert len(delta["events"]) == 1
    assert delta["events"][0]["seq"] == 2

    redacted = manager.get(
        started["job_id"], after_seq=0, include_prompts=False)
    assert "prompt_text" not in redacted["events"][0].get("payload", {})

    persisted = tmp_path / "jobs" / f"{started['job_id']}.json"
    assert persisted.is_file()
    saved = json.loads(persisted.read_text(encoding="utf-8"))
    assert saved["status"] == "succeeded"
    assert "prompt_text" not in saved["events"][0].get("payload", {})
    assert trace_buffer.in_progress is False


def test_single_slot_rejects_second_concurrent_job_with_busy_error():
    gate = threading.Event()
    entered = threading.Event()
    manager = JobManager()

    def slow_job():
        entered.set()
        gate.wait(5.0)
        return {"done": True}

    first = manager.start("edit", slow_job)
    assert entered.wait(2.0)
    assert manager.active()["job_id"] == first["job_id"]

    with pytest.raises(JobBusyError) as exc_info:
        manager.start("generate", lambda: {"ok": True})
    assert exc_info.value.active_job_id == first["job_id"]

    gate.set()
    assert manager.wait(first["job_id"], timeout=5.0)["status"] == "succeeded"

    second = manager.start("generate", lambda: {"ok": True})
    assert manager.wait(second["job_id"], timeout=5.0)["status"] == "succeeded"
    assert len(manager.list_jobs()) == 2


def test_cancel_running_job_cooperatively_marks_cancelled():
    entered = threading.Event()
    manager = JobManager()

    def cancellable_job():
        entered.set()
        for _ in range(200):
            check_cancelled()
            time.sleep(0.01)
        return {"unreachable": True}

    started = manager.start("construct", cancellable_job)
    assert entered.wait(2.0)

    requested = manager.cancel(started["job_id"], "user clicked stop")
    assert requested["cancel_requested"] is True

    done = manager.wait(started["job_id"], timeout=5.0)
    assert done["status"] == "cancelled"
    assert "user clicked stop" in done["error"]
    assert manager.active() is None


def test_failed_job_captures_error_and_status_code():
    manager = JobManager()

    def failing_job():
        raise _HttpLikeError(422, "invalid parameter override")

    started = manager.start("edit", failing_job)
    done = manager.wait(started["job_id"], timeout=5.0)

    assert done["status"] == "failed"
    assert done["error"] == "invalid parameter override"
    assert done["error_status"] == 422
    assert manager.active() is None


def test_unknown_job_raises_not_found_and_shutdown_cancels_active():
    entered = threading.Event()
    manager = JobManager()

    with pytest.raises(JobNotFoundError):
        manager.get("job_missing")
    with pytest.raises(JobNotFoundError):
        manager.cancel("job_missing")

    def waiting_job():
        entered.set()
        for _ in range(200):
            check_cancelled()
            time.sleep(0.01)
        return {}

    started = manager.start("generate", waiting_job)
    assert entered.wait(2.0)
    manager.shutdown(timeout=5.0)

    done = manager.get(started["job_id"])
    assert done["status"] == "cancelled"
    assert "shutting down" in done["error"]

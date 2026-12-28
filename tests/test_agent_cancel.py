"""Unit tests for cooperative job cancellation (P25-01)."""

from __future__ import annotations

import pytest

from aturb.agent.cancel import (
    CancellableModelClient,
    CancellationToken,
    JobCancelledError,
    cancellation_scope,
    check_cancelled,
    current_cancel_token,
)
from aturb.agent.trace import TracedModelClient, TraceRecorder, read_trace
from aturb.agent.types import ModelRequest, ModelResponse


class _StubClient:
    def __init__(self, on_call=None) -> None:
        self.calls = 0
        self._on_call = on_call

    def complete(self, request):
        self.calls += 1
        if self._on_call is not None:
            self._on_call()
        return {"ok": True, "request": request}


def test_token_starts_clear_and_keeps_first_reason():
    token = CancellationToken()
    assert token.is_cancelled is False
    assert token.reason == ""
    token.check()

    token.cancel("stop now")
    token.cancel("second reason ignored")
    assert token.is_cancelled is True
    assert token.reason == "stop now"
    with pytest.raises(JobCancelledError, match="stop now"):
        token.check()


def test_cancellation_scope_restores_previous_token():
    assert current_cancel_token() is None
    outer = CancellationToken()
    inner = CancellationToken()
    with cancellation_scope(outer):
        assert current_cancel_token() is outer
        with cancellation_scope(inner):
            assert current_cancel_token() is inner
            inner.cancel("inner stop")
            with pytest.raises(JobCancelledError, match="inner stop"):
                check_cancelled()
        assert current_cancel_token() is outer
        check_cancelled()
    assert current_cancel_token() is None


def test_cancellable_client_blocks_before_call_when_already_cancelled():
    token = CancellationToken()
    token.cancel("pre-cancelled")
    stub = _StubClient()
    wrapped = CancellableModelClient(stub, token)

    with pytest.raises(JobCancelledError, match="pre-cancelled"):
        wrapped.complete("req-1")
    assert stub.calls == 0


def test_cancellable_client_raises_after_inflight_call_via_context_scope():
    token = CancellationToken()
    stub = _StubClient(on_call=lambda: token.cancel("cancelled mid-call"))
    wrapped = CancellableModelClient(stub)

    with cancellation_scope(token):
        with pytest.raises(JobCancelledError, match="cancelled mid-call"):
            wrapped.complete("req-2")
    assert stub.calls == 1


def test_traced_client_stops_before_model_call_when_already_cancelled(tmp_path):
    token = CancellationToken()
    token.cancel("cancelled before llm")
    calls = 0

    class _Client:
        def complete(self, request):
            nonlocal calls
            calls += 1
            return ModelResponse(text="ok", input_tokens=1, output_tokens=1)

    trace = TraceRecorder(tmp_path)
    traced = TracedModelClient(_Client(), trace, phase="generate")
    req = ModelRequest(prompt="make a plate",
                       model="test-model", max_output_tokens=32)

    with cancellation_scope(token):
        with pytest.raises(JobCancelledError, match="cancelled before llm"):
            traced.complete(req)

    assert calls == 0
    assert not (tmp_path / "trace.jsonl").exists()


def test_traced_client_records_inflight_response_then_raises_on_cancel(tmp_path):
    token = CancellationToken()
    calls = 0

    class _Client:
        def complete(self, request):
            nonlocal calls
            calls += 1
            token.cancel("cancelled during llm")
            return ModelResponse(text="done", input_tokens=10, output_tokens=5)

    trace = TraceRecorder(tmp_path)
    traced = TracedModelClient(_Client(), trace, phase="edit")
    req = ModelRequest(prompt="change width",
                       model="test-model", max_output_tokens=32)

    with cancellation_scope(token):
        with pytest.raises(JobCancelledError, match="cancelled during llm"):
            traced.complete(req)

    assert calls == 1
    events = read_trace(tmp_path / "trace.jsonl")["events"]
    assert [ev["kind"] for ev in events] == ["llm_request", "llm_response"]
    assert events[1]["status"] == "ok"

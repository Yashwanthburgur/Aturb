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

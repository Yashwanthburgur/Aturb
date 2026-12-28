"""Cooperative cancellation primitives for long-running agent jobs.

Cancellation is checked between model calls and build steps rather than by
killing threads mid-flight, so workspaces and revision folders stay intact.
"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Iterator
from contextlib import contextmanager

_CURRENT_TOKEN: contextvars.ContextVar[CancellationToken | None] = (
    contextvars.ContextVar("aturb_cancel_token", default=None)
)


class JobCancelledError(RuntimeError):
    """Raised when an active agent run observes a cancellation request."""


class CancellationToken:
    """Thread-safe cooperative cancellation flag with an optional reason."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason = ""

    @property
    def is_cancelled(self) -> bool:
        """Return True once ``cancel`` has been called."""
        return self._event.is_set()

    @property
    def reason(self) -> str:
        """Return the cancellation reason, or empty text when not cancelled."""
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "cancelled by user") -> None:
        """Mark the token cancelled; first caller's non-empty reason wins."""
        with self._lock:
            if not self._event.is_set():
                self._reason = reason.strip() or "cancelled by user"
                self._event.set()

    def check(self) -> None:
        """Raise ``JobCancelledError`` when cancellation has been requested."""
        if self._event.is_set():
            raise JobCancelledError(self.reason or "cancelled by user")


def current_cancel_token() -> CancellationToken | None:
    """Return the active ``CancellationToken`` for the current context."""
    return _CURRENT_TOKEN.get()


def check_cancelled(token: CancellationToken | None = None) -> None:
    """Raise ``JobCancelledError`` if the explicit or active token is set."""
    active = token if token is not None else _CURRENT_TOKEN.get()
    if active is not None:
        active.check()


@contextmanager
def cancellation_scope(
    token: CancellationToken | None,
) -> Iterator[CancellationToken | None]:
    """Bind ``token`` as the active cancellation token for this context."""
    reset = _CURRENT_TOKEN.set(token)
    try:
        yield token
    finally:
        _CURRENT_TOKEN.reset(reset)


class CancellableModelClient:
    """Wrap a model client to enforce cooperative cancellation around calls."""

    def __init__(
        self, client, token: CancellationToken | None = None,
    ) -> None:
        self._client = client
        self._token = token

    def complete(self, request):
        """Check cancellation before and after delegating to the wrapped client."""
        check_cancelled(self._token)
        response = self._client.complete(request)
        check_cancelled(self._token)
        return response

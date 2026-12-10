"""SSE stream reader for OpenAI-compatible chat completions.

The reader iterates the lines of a ``text/event-stream`` response, assembles
the delta chunks into one payload shaped like the non-streaming response, and
enforces a hard wall-clock deadline across the whole read. A stream that
trickles reasoning tokens forever is aborted with a ``StreamTimeout`` that
names the elapsed time and the reasoning/content character counts, so a
silent hang is never mistaken for a slow-but-healthy generation.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Iterable


class StreamTimeout(TimeoutError):
    """Raised when a stream exceeds the wall-clock deadline."""


def parse_sse_stream(
    lines: Iterable[str],
    *,
    deadline: float,
    clock: Callable[[], float] = time.monotonic,
    started: float | None = None,
) -> dict[str, Any]:
    """Parse SSE lines into the assembled payload dict.

    ``lines`` is an iterable of decoded lines. ``deadline`` is a
    ``time.monotonic()`` value. Raises ``StreamTimeout`` when the deadline
    passes before the stream ends.
    """
    started = clock() if started is None else started
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    reasoning_chars = 0
    content_chars = 0
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    for raw in lines:
        if clock() >= deadline:
            raise StreamTimeout(_timeout_message(
                clock() - started, reasoning_chars, content_chars))
        line = raw.rstrip("\r\n")
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            continue
        data = line[len("data:"):].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except ValueError as exc:
            raise ValueError(f"the stream chunk is not JSON: {exc}") from None
        if not isinstance(chunk, dict):
            continue
        choices = chunk.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                delta = first.get("delta")
                if isinstance(delta, dict):
                    piece = delta.get("content")
                    if isinstance(piece, str):
                        content_parts.append(piece)
                        content_chars += len(piece)
                    reasoning = delta.get("reasoning_content")
                    if not isinstance(reasoning, str):
                        reasoning = delta.get("reasoning")
                    if isinstance(reasoning, str):
                        reasoning_parts.append(reasoning)
                        reasoning_chars += len(reasoning)
                finish = first.get("finish_reason")
                if isinstance(finish, str):
                    finish_reason = finish
        chunk_usage = chunk.get("usage")
        if isinstance(chunk_usage, dict):
            usage = chunk_usage
    content = "".join(content_parts)
    reasoning = "".join(reasoning_parts)
    message: dict[str, Any] = {"content": content}
    if reasoning:
        message["reasoning_content"] = reasoning
    return {
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": usage if usage is not None else {},
    }


def read_sse_response(
    response: Any,
    timeout_s: float,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Read one response and return the assembled payload dict.

    A ``text/event-stream`` response is parsed as SSE with a hard wall-clock
    deadline of ``timeout_s`` seconds. Any other content type is read whole
    and parsed as JSON, so mock transports and providers that ignore
    ``stream=true`` still parse cleanly.
    """
    started = clock()
    deadline = started + timeout_s
    content_type = _content_type(response)
    if "text/event-stream" not in content_type:
        raw = response.read()
        text = raw.decode(
            "utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"the response is not JSON: {exc}") from None
        if not isinstance(payload, dict):
            raise ValueError("the response is not a JSON object")
        return payload
    try:
        return parse_sse_stream(
            _iter_lines(response), deadline=deadline, clock=clock, started=started)
    except BaseException:
        _close(response)
        raise


def _iter_lines(response: Any):
    """Yield decoded lines from a streaming response."""
    for raw in response:
        if isinstance(raw, bytes):
            yield raw.decode("utf-8", errors="replace")
        else:
            yield str(raw)


def _content_type(response: Any) -> str:
    """Return the Content-Type header of a response, or an empty string."""
    headers = getattr(response, "headers", None)
    if headers is None:
        return ""
    try:
        value = headers.get("Content-Type", "")
    except Exception:
        return ""
    return str(value or "").lower()


def _close(response: Any) -> None:
    """Close a response, ignoring failures."""
    try:
        response.close()
    except Exception:
        pass


def _timeout_message(elapsed: float, reasoning_chars: int, content_chars: int) -> str:
    """Return the diagnostic message of a deadline expiry."""
    return (f"timed out after {elapsed:.1f} s "
            f"(streamed {reasoning_chars} reasoning chars, "
            f"{content_chars} content chars)")

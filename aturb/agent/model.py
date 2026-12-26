"""The model client: one request in, one response out.

The client makes the call recorded in
[`docs/api_notes/model.md`](../../docs/api_notes/model.md): a Chat Completions
request, and a response that carries the generated text and the two token
counts. It reads only the fields that note records, retries transient
transport failures inside one call, and never puts the API key in an error
message. When the configuration enables streaming, the request asks for a
server-sent-events stream and the response is assembled from the chunks under
a hard wall-clock deadline, so a trickling stream fails fast with a
diagnostic instead of hanging silently.

The reasoning effort is the one optional field of the request body. It is sent
only when the configuration names one, so a request without one is exactly the
request that was sent before. The extra body is the other optional part: when
the configuration names one, its items are copied into the request body
verbatim, except the reserved keys the client sets itself.

The transport is a parameter, so the tests never touch the network. The default
transport is the one that talks to the provider over `urllib.request`.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from aturb.agent.http_retry import MAX_HTTP_RETRIES
from aturb.agent.http_retry import request_with_retries as _request_with_retries
from aturb.agent.http_stream import read_sse_response
from aturb.agent.types import AgentError, ModelRequest, ModelResponse

CHAT_COMPLETIONS_PATH = "/chat/completions"
REDACTED = "<redacted>"
DEFAULT_TIMEOUT_S = 300.0  # starting default
MAX_TIMEOUT_RETRIES = 1  # starting default
RESERVED_BODY_KEYS = frozenset({
    "model", "messages", "max_tokens", "stream", "stream_options",
})

Transport = Callable[[str, dict[str, Any], dict[str, str], float], str]


class _TimeoutRetryExhausted(Exception):
    """Stop the shared retry loop after the timeout-specific budget."""

    def __init__(self, original):
        self.original = original


def _is_timeout(exc):
    return isinstance(exc, TimeoutError) or (
        isinstance(exc, urllib.error.URLError)
        and isinstance(exc.reason, TimeoutError))


def request_with_retries(
    transport: Transport,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
    max_retries: int,
    sleep_fn: Callable[[float], None],
    *,
    max_timeout_retries: int = MAX_TIMEOUT_RETRIES,
) -> str:
    """Use the shared retry loop with a smaller budget for timeouts."""
    timeout_attempts = 0

    def capped_transport(url, body, headers, timeout):
        nonlocal timeout_attempts
        try:
            return transport(url, body, headers, timeout)
        except (urllib.error.URLError, TimeoutError) as exc:
            if _is_timeout(exc):
                timeout_attempts += 1
                if timeout_attempts >= 1 + max_timeout_retries:
                    raise _TimeoutRetryExhausted(exc) from exc
            raise

    return _request_with_retries(
        capped_transport, url, body, headers, timeout, max_retries, sleep_fn)


def http_transport(
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> str:
    """Send one request with urllib and return the response text."""
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def http_stream_transport(
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> str:
    """Send one streaming request and return the assembled response as JSON.

    The response is read as server-sent events with a hard wall-clock
    deadline of ``timeout`` seconds across the whole stream. A non-SSE
    response is read whole and returned as-is, so a provider that ignores
    ``stream=true`` still parses cleanly.
    """
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = read_sse_response(response, timeout)
    return json.dumps(payload)


class HttpModelClient:
    """A client that turns one model request into one model response.

    The base URL, the model, the endpoint and the provider are configuration,
    not code: nothing here names a particular model. The model of the request
    wins over the model of the client, so one client can serve one run.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        timeout: float = DEFAULT_TIMEOUT_S,
        transport: Transport | None = None,
        *,
        endpoint: str = CHAT_COMPLETIONS_PATH,  # starting default
        provider: str = "",  # starting default
        reasoning_effort: str = "",  # starting default
        extra_body: dict[str, Any] | None = None,  # starting default
        max_retries: int = MAX_HTTP_RETRIES,
        sleep_fn: Callable[[float], None] = time.sleep,
        stream: bool = False,
        max_timeout_retries: int = MAX_TIMEOUT_RETRIES,  # starting default
    ) -> None:
        """Take the configuration of the call and the transport that makes it."""
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.stream = bool(stream)
        if transport is not None:
            self.transport: Transport = transport
        elif self.stream:
            self.transport = http_stream_transport
        else:
            self.transport = http_transport
        self.endpoint = endpoint
        self.provider = provider
        self.reasoning_effort = reasoning_effort
        self.extra_body = dict(extra_body) if extra_body else {}
        self.max_retries = max_retries
        self.sleep_fn = sleep_fn
        self.max_timeout_retries = max_timeout_retries

    @classmethod
    def from_settings(
        cls,
        settings: dict,
        api_key: str,
        *,
        transport: Transport | None = None,
        timeout: float | None = None,
        max_timeout_retries: int | None = None,
    ) -> "HttpModelClient":
        """Build a client from the agent settings of a configuration.

        The settings name the base URL, the model, the timeout, the provider
        and the optional reasoning effort. The API key is never read from the
        settings: it comes from the environment variable they name.
        """
        request_timeout = float(settings.get(
            "request_timeout_s", DEFAULT_TIMEOUT_S))
        resolved_max_timeout_retries = (
            int(settings.get("max_timeout_retries", MAX_TIMEOUT_RETRIES))
            if max_timeout_retries is None else max_timeout_retries)
        return cls(
            base_url=str(settings["base_url"]),
            model=str(settings["model"]),
            api_key=api_key,
            timeout=request_timeout if timeout is None else timeout,
            transport=transport,
            provider=str(settings["provider"]),
            reasoning_effort=str(settings.get("reasoning_effort", "")),
            extra_body=settings.get("extra_body"),
            stream=bool(settings.get("stream", False)),
            max_timeout_retries=resolved_max_timeout_retries,
        )

    def complete(self, request: ModelRequest) -> ModelResponse:
        """Send one request to the model and return its response."""
        url = self.base_url.rstrip("/") + self.endpoint
        body = self._request_body(request)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if self.stream else "application/json",
        }
        try:
            try:
                text = request_with_retries(
                    self.transport, url, body, headers, self.timeout,
                    self.max_retries, self.sleep_fn,
                    max_timeout_retries=self.max_timeout_retries)
            except _TimeoutRetryExhausted as exc:
                raise exc.original from exc
            except urllib.error.HTTPError as exc:
                raise AgentError(
                    self._safe(
                        f"{self._label()} request failed with HTTP status {exc.code}: {exc.reason}")
                ) from None
        except TimeoutError as exc:
            detail = str(exc).strip()
            suffix = f": {detail}" if detail else ""
            raise AgentError(
                self._safe(
                    f"{self._label()} request timed out after {self.timeout} s{suffix}")
            ) from None
        except urllib.error.URLError as exc:
            if _is_timeout(exc):
                detail = str(exc.reason).strip()
                suffix = f": {detail}" if detail else ""
                raise AgentError(
                    self._safe(
                        f"{self._label()} request timed out after {self.timeout} s{suffix}")
                ) from None
            raise AgentError(
                self._safe(f"{self._label()} request failed: {exc.reason}")
            ) from None
        except AgentError as exc:
            raise AgentError(self._safe(str(exc))) from None
        except Exception as exc:
            raise AgentError(
                self._safe(f"{self._label()} request failed: {exc}")
            ) from None
        return self._parse_response(text)

    def _request_body(self, request: ModelRequest) -> dict[str, Any]:
        """Build the request body recorded in the API notes.

        The reasoning effort is optional: it is sent only when the
        configuration names one, so a request without one carries exactly the
        fields it carried before. The extra body is optional too: when it is
        empty the body is exactly the body that was sent before, and when it
        is not, its items are copied in verbatim, except the reserved keys
        the body already carries. A request without images carries the prompt
        as a plain string, exactly as before; a request with images carries a
        list of content parts, one text part followed by one image part per
        image, in order.
        """
        body: dict[str, Any] = {
            "model": request.model or self.model,
            "messages": [{"role": "user", "content": self._user_content(request)}],
            "max_tokens": request.max_output_tokens,
            "stream": self.stream,
        }
        if self.stream:
            body["stream_options"] = {"include_usage": True}
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        if self.extra_body:
            for key, value in self.extra_body.items():
                if key in RESERVED_BODY_KEYS:
                    continue
                body[key] = value
        return body

    def _user_content(self, request: ModelRequest) -> Any:
        """Return the user message content for the request.

        Without images the content is the prompt string, byte-for-byte what
        was sent before images existed. With images it is a list of content
        parts: one text part, then one ``image_url`` part per image, in the
        order the images were attached.
        """
        if not request.images:
            return request.prompt
        content: list[dict[str, Any]] = [
            {"type": "text", "text": request.prompt}]
        for image in request.images:
            encoded = base64.b64encode(image.data).decode("ascii")
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{image.media_type};base64,{encoded}"},
            })
        return content

    def _parse_response(self, text: str) -> ModelResponse:
        """Read the generated text and the token counts out of the response."""
        try:
            payload = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise AgentError(
                self._safe(f"the {self._label()} response is not JSON: {exc}")
            ) from None
        if not isinstance(payload, dict):
            raise AgentError(
                f"the {self._label()} response is not a JSON object")
        answer = _response_text(payload)
        if not answer:
            raise AgentError(self._empty_text_error(payload))
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            raise AgentError(
                f"the {self._label()} response has no token usage")
        input_tokens = usage.get("prompt_tokens")
        output_tokens = usage.get("completion_tokens")
        if not _is_count(input_tokens):
            raise AgentError(
                f"the {self._label()} response has no input token count")
        if not _is_count(output_tokens):
            raise AgentError(
                f"the {self._label()} response has no output token count")
        message = _first_choice(payload).get("message")
        message = message if isinstance(message, dict) else {}
        reasoning = message.get(
            "reasoning_content") or message.get("reasoning")
        reasoning_chars = len(reasoning) if isinstance(reasoning, str) else 0
        return ModelResponse(
            text=answer,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            reasoning_chars=reasoning_chars,
        )

    def _label(self) -> str:
        """Return the name of the provider for the error messages."""
        return f"{self.provider} model" if self.provider else "model"

    def _safe(self, message: str) -> str:
        """Replace the API key in a message with a placeholder."""
        if not self.api_key:
            return message
        return message.replace(self.api_key, REDACTED)

    def _empty_text_error(self, payload: dict[str, Any]) -> str:
        """Explain an empty answer when the response says why it is empty."""
        first = _first_choice(payload)
        message = first.get("message")
        message = message if isinstance(message, dict) else {}
        finish = first.get("finish_reason")
        reasoning = message.get(
            "reasoning_content") or message.get("reasoning")
        has_reasoning = isinstance(reasoning, str) and bool(reasoning.strip())
        if finish != "length" and not has_reasoning:
            return f"the {self._label()} response has no generated text"
        usage = payload.get("usage")
        tokens = usage.get("completion_tokens") if isinstance(
            usage, dict) else None
        suffix = f" (completion_tokens={tokens})" if _is_count(tokens) else ""
        if finish == "length":
            return (f"the {self._label()} response hit the output-token limit "
                    f"(finish_reason=length) during reasoning before emitting "
                    f"final text{suffix}")
        return (f"the {self._label()} response ended during reasoning before "
                f"emitting final text (finish_reason={finish or 'unknown'}){suffix}")


def _first_choice(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the first choice object, or an empty object when it is absent."""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return {}
    first = choices[0]
    return first if isinstance(first, dict) else {}


def _response_text(payload: dict[str, Any]) -> str | None:
    """Return the generated text, or None when the response does not hold it."""
    first = _first_choice(payload)
    message = first.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if not isinstance(content, str):
        return None
    return content


def _is_count(value: Any) -> bool:
    """Return True when a value is a whole number of tokens."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def vision_client_from_config(cfg: dict) -> HttpModelClient:
    """Build the vision client from the configuration.

    The vision role starts from the ``[agent]`` settings and overrides the
    keys named in ``[agent.vision]``. The API key is read from the
    environment variable the vision role names, exactly as the text role
    reads its own; a missing key raises the same error the text factory
    raises.
    """
    from aturb.agent.config import read_api_key, vision_settings

    settings = vision_settings(cfg)
    return HttpModelClient.from_settings(settings, read_api_key(settings))


def reader_client_from_config(cfg: dict) -> HttpModelClient:
    """Build the drawing-reader client from configuration."""
    from aturb.agent.config import read_api_key, reader_settings

    settings = reader_settings(cfg)
    return HttpModelClient.from_settings(settings, read_api_key(settings))

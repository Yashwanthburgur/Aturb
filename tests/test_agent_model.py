"""Tests for the model client.

The client is tested with fake transports, so no test touches the network. The
tests check the request body the API notes record, the response the client
reads out of the answer, and the errors it raises when the call does not work.

The last tests check the production factories that build the client, so the
optional reasoning effort of the configuration is proved to reach the body of
the request.
"""

from __future__ import annotations

import json
import urllib.error
from email.message import Message
from io import BytesIO
from typing import Any

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.model import MAX_TIMEOUT_RETRIES, HttpModelClient, http_transport
from aturb.agent.types import AgentError, ModelRequest
from aturb.cli import _model_client
from clients.viewer.edit_api import _default_client_factory as _edit_client_factory
from clients.viewer.generate_api import (
    _default_client_factory as _generate_client_factory,
)

API_KEY = "test-key-must-not-be-logged"
BASE_URL = "https://example.invalid/v1"
MODEL = "some-model-id"
PROMPT = "Write one part file."


def _request(model: str = MODEL, max_output_tokens: int = 256) -> ModelRequest:
    """Return a model request for the tests."""
    return ModelRequest(prompt=PROMPT, model=model, max_output_tokens=max_output_tokens)


def _answer(text: str = "the answer", input_tokens: int = 12, output_tokens: int = 7) -> str:
    """Return a response body that holds the fields the API notes record."""
    return json.dumps({
        "choices": [{"message": {"content": text, "reasoning_content": "thinking"}}],
        "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens},
    })


class _FakeTransport:
    """A transport that records the call and returns a canned answer."""

    def __init__(self, answer: str) -> None:
        """Take the answer the transport returns."""
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any],
                               dict[str, str], float]] = []

    def __call__(
        self,
        url: str,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> str:
        """Record the call and return the canned answer."""
        self.calls.append((url, body, headers, timeout))
        return self.answer


def _failing_transport(failure: Exception):
    """Return a transport that always fails with the given error."""

    def transport(
        url: str,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> str:
        raise failure

    return transport


def _counting_failure(failure: Exception):
    """Return a call list and a transport that always raises ``failure``."""
    calls = []

    def transport(*args):
        calls.append(args)
        raise failure

    return calls, transport


def _http_error() -> urllib.error.HTTPError:
    """Return the error of a non-success status."""
    return urllib.error.HTTPError(
        f"{BASE_URL}/chat/completions", 401, "Unauthorized", Message(), BytesIO(b"")
    )


def _client(transport, **overrides) -> HttpModelClient:
    """Return a client with a fake transport."""
    settings: dict[str, Any] = {
        "base_url": BASE_URL,
        "model": MODEL,
        "api_key": API_KEY,
        "timeout": 5.0,
        "transport": transport,
    }
    settings.update(overrides)
    return HttpModelClient(**settings)


def test_a_good_response_becomes_a_model_response():
    """A response with the recorded fields becomes a model response."""
    client = _client(_FakeTransport(_answer()))

    response = client.complete(_request())
    assert response.text == "the answer"
    assert response.input_tokens == 12
    assert response.output_tokens == 7


def test_the_request_body_holds_the_recorded_fields():
    """The body holds the fields the API notes record, and nothing else."""
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request())

    _, body, _, _ = transport.calls[0]
    assert set(body) == {"model", "messages", "max_tokens", "stream"}
    assert body["model"] == MODEL
    assert body["messages"] == [{"role": "user", "content": PROMPT}]
    assert body["max_tokens"] == 256
    assert body["stream"] is False


def test_the_request_body_omits_the_reasoning_effort_when_it_is_unset():
    """A client without a reasoning effort sends no reasoning effort."""
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request())

    _, body, _, _ = transport.calls[0]
    assert "reasoning_effort" not in body


def test_the_request_body_holds_the_reasoning_effort_when_it_is_set():
    """A named reasoning effort is sent in the body, and nothing else changes."""
    transport = _FakeTransport(_answer())
    client = _client(transport, reasoning_effort="low")

    client.complete(_request())

    _, body, _, _ = transport.calls[0]
    assert body["reasoning_effort"] == "low"
    assert set(body) == {"model", "messages", "max_tokens", "stream",
                         "reasoning_effort"}


def test_the_client_from_settings_uses_the_request_timeout():
    """The configured request timeout is forwarded, with a 300 s fallback."""
    settings = {
        "base_url": BASE_URL,
        "model": MODEL,
        "provider": "openai_compatible",
        "request_timeout_s": 5.0,
    }
    client = HttpModelClient.from_settings(settings, API_KEY)
    assert client.timeout == 5.0

    del settings["request_timeout_s"]
    client = HttpModelClient.from_settings(settings, API_KEY)
    assert client.timeout == 300.0


def test_the_client_from_settings_takes_the_reasoning_effort():
    """A client built from the settings carries the named reasoning effort."""
    transport = _FakeTransport(_answer())
    settings = {
        "base_url": BASE_URL,
        "model": MODEL,
        "timeout_s": 5.0,
        "provider": "openai_compatible",
        "reasoning_effort": "medium",
    }
    client = HttpModelClient.from_settings(
        settings, API_KEY, transport=transport)

    client.complete(_request())

    _, body, _, _ = transport.calls[0]
    assert body["reasoning_effort"] == "medium"


def test_the_client_from_settings_without_a_reasoning_effort_sends_none():
    """A client built from settings that name no effort sends no effort."""
    transport = _FakeTransport(_answer())
    settings = {
        "base_url": BASE_URL,
        "model": MODEL,
        "timeout_s": 5.0,
        "provider": "openai_compatible",
    }
    client = HttpModelClient.from_settings(
        settings, API_KEY, transport=transport)

    client.complete(_request())

    _, body, _, _ = transport.calls[0]
    assert "reasoning_effort" not in body


def _settings(**overrides) -> dict:
    """Return the agent settings of a configuration."""
    section = {
        "provider": "openai_compatible",
        "model": MODEL,
        "base_url": BASE_URL,
        "api_key_env": "ATURB_AGENT_API_KEY",
        "timeout_s": 5.0,
    }
    section.update(overrides)
    return agent_settings({"agent": section})


@pytest.mark.parametrize("effort", ["low", ""])
def test_every_production_factory_carries_the_reasoning_effort(monkeypatch, effort):
    """Every production factory carries the reasoning effort of the settings."""
    monkeypatch.setenv("ATURB_AGENT_API_KEY", API_KEY)
    settings = _settings(reasoning_effort=effort)

    clients = [
        _model_client(settings),
        _generate_client_factory(settings, API_KEY),
        _edit_client_factory(settings, API_KEY),
    ]

    for client in clients:
        assert isinstance(client, HttpModelClient)
        assert client.reasoning_effort == effort


@pytest.mark.parametrize("effort, expected", [("low", "low"), ("", None)])
def test_the_reasoning_effort_reaches_the_request_body(monkeypatch, effort, expected):
    """The effort of the configuration reaches the body of the request.

    The client is built by the production factory of the command line, so the
    whole chain is exercised: the configuration, the settings, the factory and
    the body that goes out.
    """
    monkeypatch.setenv("ATURB_AGENT_API_KEY", API_KEY)
    transport = _FakeTransport(_answer())
    monkeypatch.setattr("aturb.agent.model.http_transport", transport)
    settings = _settings(reasoning_effort=effort, stream=False)

    client = _model_client(settings)
    client.complete(_request())

    _, body, _, _ = transport.calls[0]
    if expected is None:
        assert "reasoning_effort" not in body
        assert set(body) == {"model", "messages", "max_tokens", "stream"}
    else:
        assert body["reasoning_effort"] == expected


def test_the_token_cap_of_the_request_is_the_one_the_body_carries():
    """The token cap is configuration, so the body carries the cap it is given."""
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request(max_output_tokens=1234))

    _, body, _, _ = transport.calls[0]
    assert body["max_tokens"] == 1234


def test_the_request_goes_to_the_configured_endpoint():
    """The URL is the base URL and the endpoint of the configuration."""
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request())

    url, _, headers, timeout = transport.calls[0]
    assert url == f"{BASE_URL}/chat/completions"
    assert headers["Authorization"] == f"Bearer {API_KEY}"
    assert headers["Content-Type"] == "application/json"
    assert timeout == 5.0


def test_the_endpoint_is_configurable():
    """A different endpoint is used when the configuration names one."""
    transport = _FakeTransport(_answer())
    client = _client(transport, endpoint="/v2/chat/completions")

    client.complete(_request())

    url, _, _, _ = transport.calls[0]
    assert url == f"{BASE_URL}/v2/chat/completions"


def test_the_model_of_the_request_wins():
    """The model of the request is the one that is sent."""
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request(model="another-model-id"))

    _, body, _, _ = transport.calls[0]
    assert body["model"] == "another-model-id"


def test_the_configured_model_is_the_fallback():
    """A request without a model uses the model of the client."""
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request(model=""))

    _, body, _, _ = transport.calls[0]
    assert body["model"] == MODEL


def test_the_default_transport_is_the_http_one():
    """A client without a transport talks to the provider over urllib."""
    client = HttpModelClient(BASE_URL, MODEL, API_KEY, 5.0)

    assert client.transport is http_transport


@pytest.mark.parametrize("content, finish, reasoning, expected", [
    ("", "stop", "", "has no generated text"),
    (None, "length", "still reasoning", "output-token limit"),
    ("", "length", "still reasoning", "output-token limit"),
])
def test_an_empty_response_has_a_specific_diagnostic(
        content, finish, reasoning, expected):
    """Empty text keeps its generic error unless reasoning exhaustion is visible."""
    body = json.dumps({
        "choices": [{
            "finish_reason": finish,
            "message": {"content": content, "reasoning_content": reasoning},
        }],
        "usage": {"prompt_tokens": 12, "completion_tokens": 7},
    })
    client = _client(_FakeTransport(body))
    with pytest.raises(AgentError) as excinfo:
        client.complete(_request())
    message = str(excinfo.value)
    assert expected in message
    if finish == "length":
        assert "finish_reason=length" in message
        assert "during reasoning before emitting final text" in message
        assert "completion_tokens=7" in message


def test_a_response_without_choices_raises():
    """A response without any choice is refused."""
    body = json.dumps({"usage": {"prompt_tokens": 12, "completion_tokens": 7}})
    client = _client(_FakeTransport(body))

    with pytest.raises(AgentError):
        client.complete(_request())


def test_a_response_without_token_usage_raises():
    """A response without the token usage is refused."""
    body = json.dumps({"choices": [{"message": {"content": "the answer"}}]})
    client = _client(_FakeTransport(body))

    with pytest.raises(AgentError) as excinfo:
        client.complete(_request())

    assert "usage" in str(excinfo.value)


@pytest.mark.parametrize(
    "usage",
    [{"completion_tokens": 7}, {"prompt_tokens": 12}],
)
def test_a_response_without_a_token_count_raises(usage):
    """A response without one of the token counts is refused."""
    body = json.dumps({
        "choices": [{"message": {"content": "the answer"}}],
        "usage": usage,
    })
    client = _client(_FakeTransport(body))

    with pytest.raises(AgentError):
        client.complete(_request())


def test_a_response_that_is_not_json_raises():
    """A response that is not JSON is refused."""
    client = _client(_FakeTransport("not json at all"))

    with pytest.raises(AgentError):
        client.complete(_request())


def test_a_non_success_status_raises():
    """A non-success status is refused and the status is in the message."""
    client = _client(_failing_transport(_http_error()))

    with pytest.raises(AgentError) as excinfo:
        client.complete(_request())

    assert "401" in str(excinfo.value)


def test_a_timeout_raises():
    """A timeout is refused and the message says so."""
    client = _client(
        _failing_transport(TimeoutError("timed out")), max_retries=0)

    with pytest.raises(AgentError) as excinfo:
        client.complete(_request())

    assert "timed out" in str(excinfo.value)


@pytest.mark.parametrize("failure", [
    TimeoutError("timed out"),
    urllib.error.URLError(TimeoutError("timed out")),
])
def test_timeouts_stop_after_the_capped_retry_budget(failure):
    """Bare and wrapped timeouts both stop after two total attempts."""
    calls, transport = _counting_failure(failure)
    client = _client(transport, sleep_fn=lambda _: None)
    with pytest.raises(AgentError):
        client.complete(_request())
    assert len(calls) == 1 + MAX_TIMEOUT_RETRIES


@pytest.mark.parametrize("status", [429, 503])
def test_transient_http_errors_keep_the_full_retry_budget(status):
    """Fast transient HTTP errors still use all six attempts."""
    failure = urllib.error.HTTPError(
        BASE_URL, status, "retry", Message(), BytesIO(b""))
    calls, transport = _counting_failure(failure)
    client = _client(transport, sleep_fn=lambda _: None)
    with pytest.raises(AgentError):
        client.complete(_request())
    assert len(calls) == 6


def test_a_transport_failure_raises():
    """A transport that fails is refused and the reason is in the message."""
    client = _client(_failing_transport(RuntimeError("the socket went away")))

    with pytest.raises(AgentError) as excinfo:
        client.complete(_request())

    assert "the socket went away" in str(excinfo.value)


def test_the_client_calls_the_transport_once():
    """One request is one call of the transport."""
    transport = _FakeTransport(_answer())
    client = _client(transport)

    client.complete(_request())

    assert len(transport.calls) == 1


@pytest.mark.parametrize(
    "failure",
    [
        _http_error(),
        TimeoutError("timed out"),
        RuntimeError("the socket went away"),
        RuntimeError(f"the key {API_KEY} was refused"),
    ],
)
def test_the_api_key_is_in_no_error_message(failure):
    """No error message carries the API key."""
    client = _client(_failing_transport(failure), max_retries=0)

    with pytest.raises(AgentError) as excinfo:
        client.complete(_request())

    assert API_KEY not in str(excinfo.value)

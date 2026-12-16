"""Tests for the visual critic core: dataclasses, parser and execution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from aturb.agent.critic import (
    CriticFinding,
    CriticParseError,
    CriticResult,
    compose_critic_prompt,
    critic_prompt_version,
    critique_renders,
    parse_critic_reply,
)
from aturb.agent.trace import TraceRecorder
from aturb.agent.types import ModelResponse

PASS_REPLY = "VERDICT: PASS"
ISSUE_REPLY = (
    "VERDICT: ISSUES\n"
    "FINDING:\n"
    "severity: high\n"
    "view: front\n"
    "feature: flange\n"
    "observation: the flange is on the wrong side\n"
    "suggested_fix: move the flange to the opposite end\n"
)
MULTI_REPLY = ISSUE_REPLY + (
    "FINDING:\n"
    "severity: low\n"
    "view: iso\n"
    "feature: hole\n"
    "observation: one hole is missing\n"
    "suggested_fix: add the missing hole\n"
)


def _png(path: Path) -> Path:
    Image.new("RGB", (32, 32), (200, 200, 200)).save(path, format="PNG")
    return path


class _FakeClient:
    def __init__(self, replies):
        self._replies = list(replies)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self._replies) - 1)
        return ModelResponse(text=self._replies[index], input_tokens=100,
                             output_tokens=50)


def _settings(**overrides):
    base = {"model": "critic-model", "max_input_tokens": 20000,
            "max_output_tokens": 4000, "image_token_estimate": 1500,
            "input_price_per_mtok": 1.0, "output_price_per_mtok": 2.0}
    base.update(overrides)
    return base


def test_finding_rejects_bad_severity_and_view():
    with pytest.raises(ValueError):
        CriticFinding("critical", "iso", "f", "o", "s")
    with pytest.raises(ValueError):
        CriticFinding("high", "back", "f", "o", "s")
    with pytest.raises(ValueError):
        CriticFinding("high", "iso", "", "o", "s")


def test_finding_round_trip():
    finding = CriticFinding("high", "front", "flange", "wrong side", "move it")
    assert CriticFinding.from_dict(finding.to_dict()) == finding


def test_result_high_severity_helpers():
    finding = CriticFinding("high", "front", "flange", "wrong side", "move it")
    result = CriticResult("ok", (finding,), "summary",
                          100, 50, 0.001, "v", "raw")
    assert result.has_high_severity is True
    assert result.high_severity_findings == (finding,)
    assert result.to_dict()["findings"][0]["severity"] == "high"


def test_parse_pass():
    findings, summary = parse_critic_reply(PASS_REPLY)
    assert findings == () and summary == "No visual discrepancies found."


def test_parse_single_and_multiple():
    findings, _ = parse_critic_reply(ISSUE_REPLY)
    assert len(findings) == 1 and findings[0].severity == "high"
    findings, _ = parse_critic_reply(MULTI_REPLY)
    assert len(findings) == 2 and findings[1].severity == "low"


def test_parse_markdown_wrapped():
    wrapped = "```text\n" + ISSUE_REPLY + "```\n"
    findings, _ = parse_critic_reply(wrapped)
    assert len(findings) == 1


def test_parse_malformed_raises():
    with pytest.raises(CriticParseError):
        parse_critic_reply("not a verdict")
    with pytest.raises(CriticParseError):
        parse_critic_reply("VERDICT: ISSUES\nno blocks")
    with pytest.raises(CriticParseError):
        parse_critic_reply("VERDICT: ISSUES\nFINDING:\nseverity: high\n")


def test_compose_prompt_includes_requirement_and_measured():
    prompt = compose_critic_prompt("Build a plate", step_title="base",
                                   measured_summary="bbox 80x40x6")
    assert "Build a plate" in prompt
    assert "bbox 80x40x6" in prompt
    assert critic_prompt_version()


def test_critique_sends_image_and_records_trace(tmp_path):
    sheet = _png(tmp_path / "sheet.png")
    client = _FakeClient([ISSUE_REPLY])
    trace = TraceRecorder(tmp_path)
    result = critique_renders("Build a plate", sheet, client=client,
                              settings=_settings(), trace=trace)
    assert result.status == "ok" and len(result.findings) == 1
    assert client.requests[0].images[0].label == "contact_sheet"
    assert client.requests[0].images[0].media_type == "image/png"
    events = [json.loads(line) for line in
              (tmp_path / "trace.jsonl").read_text().splitlines()]
    kinds = [event["kind"] for event in events]
    assert "llm_request" in kinds and "llm_response" in kinds
    assert "critic_done" in kinds
    request_event = next(e for e in events if e["kind"] == "llm_request")
    assert request_event["payload"]["role"] == "critic"
    assert "data" not in json.dumps(request_event["payload"])
    assert "base64" not in json.dumps(request_event["payload"])


def test_critique_refuses_over_token_cap(tmp_path):
    sheet = _png(tmp_path / "sheet.png")
    client = _FakeClient([ISSUE_REPLY])
    result = critique_renders("Build a plate", sheet, client=client,
                              settings=_settings(max_input_tokens=10))
    assert result.status == "error"
    assert "input token cap" in result.error
    assert not client.requests


def test_critique_retries_once_on_parse_error(tmp_path):
    sheet = _png(tmp_path / "sheet.png")
    client = _FakeClient(["not a verdict", ISSUE_REPLY])
    result = critique_renders("Build a plate", sheet, client=client,
                              settings=_settings())
    assert result.status == "ok" and len(result.findings) == 1
    assert len(client.requests) == 2
    assert "could not be parsed" in client.requests[1].prompt


def test_critique_fails_after_two_bad_replies(tmp_path):
    sheet = _png(tmp_path / "sheet.png")
    client = _FakeClient(["not a verdict", "still not a verdict"])
    result = critique_renders("Build a plate", sheet, client=client,
                              settings=_settings())
    assert result.status == "error"
    assert "could not be parsed" in result.error
    assert len(client.requests) == 2


def test_critique_view_paths(tmp_path):
    views = {name: _png(tmp_path / f"{name}.png")
             for name in ("iso", "front", "top", "right")}
    client = _FakeClient([PASS_REPLY])
    result = critique_renders("Build a plate", view_paths=views,
                              client=client, settings=_settings())
    assert result.status == "ok"
    assert len(client.requests[0].images) == 4
    assert client.requests[0].images[0].label == "iso"

"""Offline execution-trace tests using the stub pack and canned model clients."""
from __future__ import annotations

import json
from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.construct import construct_part
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.trace import TraceRecorder, read_trace
from aturb.agent.types import ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

ROOT = Path(__file__).resolve().parents[1]
PACK = load_manifest(ROOT / "packs" / "stub" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
PLAN = json.dumps({"summary": "base then holes", "steps": [
    {"title": "base", "instruction": "build base", "verify_focus": "solid"},
    {"title": "holes", "instruction": "add holes", "verify_focus": "holes"},
]})


class Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []
        self.api_key = ""

    def complete(self, request):
        self.requests.append(request)
        answer = self.answers[min(
            len(self.requests) - 1, len(self.answers) - 1)]
        return ModelResponse(answer, input_tokens=100, output_tokens=50)


def settings():
    return agent_settings({"agent": {"model": "fake", "max_attempts": 1}})


def runner():
    return StubRunner(settings={}, pack_dir=PACK.pack_dir)


def kinds(path: Path) -> list[str]:
    return [event["kind"] for event in read_trace(path)["events"]]


def test_recorder_writes_filters_and_redacts(tmp_path):
    recorder = TraceRecorder(tmp_path)
    recorder.record("generate", "llm_request", "request", payload={
        "prompt_text": "exact prompt", "api_key": "SECRET_VALUE",
        "Authorization": "Bearer SECRET_VALUE",
        "image": {"media_type": "image/png", "data": b"abc", "label": "front"},
        "encoded": "data:image/png;base64,YWJjZA==",
    })
    recorder.record("generate", "llm_response", "response", payload={
        "response_preview": "answer", "input_tokens": 3, "output_tokens": 2})
    path = tmp_path / "trace.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["seq"] for row in rows] == [1, 2]
    assert "SECRET_VALUE" not in path.read_text()
    assert rows[0]["payload"]["image"]["data"] == {
        "media_type": "image/png", "bytes": 3, "label": "front"}
    assert rows[0]["payload"]["encoded"]["media_type"] == "image/png"
    assert read_trace(path, after_seq=1)["events"][0]["kind"] == "llm_response"
    stripped = read_trace(path, include_prompts=False)["events"][0]["payload"]
    assert "prompt_text" not in stripped and "response_preview" not in stripped


def test_generate_trace_contains_prompt_usage_build_and_verify(tmp_path):
    client = Client([GOOD])
    result = generate_part("Build a plate", tmp_path / "ws", client, runner(),
                           settings(), PACK, 60)
    assert result.status == "ok"
    events = read_trace(tmp_path / "ws" / "trace.jsonl")["events"]
    assert [event["kind"]
            for event in events][:2] == ["run_start", "llm_request"]
    assert events[-1]["kind"] == "run_done"
    request = next(event for event in events if event["kind"] == "llm_request")
    assert "Build a plate" in request["payload"]["prompt_text"]
    response = next(
        event for event in events if event["kind"] == "llm_response")
    assert response["payload"]["input_tokens"] == 100
    assert response["payload"]["output_tokens"] == 50
    assert "cad_build" in kinds(tmp_path / "ws" / "trace.jsonl")
    assert "step_verify" in kinds(tmp_path / "ws" / "trace.jsonl")


def test_model_trace_redacts_client_secret(tmp_path):
    secret = "TRACE_CLIENT_SECRET_123"
    client = Client([GOOD])
    client.api_key = secret
    requirement = "Build " + secret
    result = generate_part(requirement, tmp_path / "ws", client, runner(),
                           settings(), PACK, 60)
    assert result.status == "ok"
    path = tmp_path / "ws" / "trace.jsonl"
    assert secret not in path.read_text()
    request = next(event for event in read_trace(path)["events"]
                   if event["kind"] == "llm_request")
    assert request["payload"]["prompt_chars"] == len(client.requests[0].prompt)


def test_edit_trace_has_change_report_and_latest_run(tmp_path):
    workspace = tmp_path / "ws"
    initial = generate_part("Build a plate", workspace, Client([GOOD]), runner(),
                            settings(), PACK, 60)
    write_generate_manifest(initial)
    result = edit_part(workspace, "Make it thicker", Client([GOOD]), runner(),
                       settings(), PACK, 60)
    assert result.status == "ok"
    events = read_trace(workspace / "trace.jsonl")["events"]
    assert events[0]["kind"] == "run_start" and events[-1]["kind"] == "run_done"
    assert any(event["kind"] == "step_check" for event in events)
    assert any(event["phase"] == "edit" and event["kind"] == "llm_request"
               for event in events)
    assert len({event["run_id"] for event in events}) == 1


def test_construct_trace_is_unified_and_ordered(tmp_path):
    client = Client([PLAN, GOOD, GOOD])
    result = construct_part("Build a plate", "part0001", tmp_path / "ws", client,
                            runner(), settings(), PACK, render_views=False)
    assert result.passed
    events = read_trace(tmp_path / "ws" / "trace.jsonl")["events"]
    sequence = [event["kind"] for event in events]
    assert sequence[0] == "run_start" and sequence[-1] == "run_done"
    assert sequence.index("plan_start") < sequence.index("llm_request")
    assert sequence.count("step_start") == 2
    assert sum(event["kind"] == "step_check" and event["phase"] == "construct"
               for event in events) == 2
    assert sequence.count("cad_build") == 2
    assert sequence.count("step_verify") == 2
    assert len({event["run_id"] for event in events}) == 1
    assert any(event["payload"].get("checks") for event in events
               if event["kind"] == "step_check")

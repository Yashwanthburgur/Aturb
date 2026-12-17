"""Offline integration tests for bounded visual review during construction."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.construct import construct_part
from aturb.agent.construct_critic import format_critic_repair_feedback
from aturb.agent.construct_plan import parse_plan_response
from aturb.agent.critic import CriticFinding
from aturb.agent.types import ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

ROOT = Path(__file__).resolve().parents[1]
PACK = load_manifest(ROOT / "packs" / "stub" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
BAD = "# STUB: fail=syntax_error\n"
PASS = "VERDICT: PASS"


def issue(severity="high"):
    return ("VERDICT: ISSUES\nFINDING:\n"
            f"severity: {severity}\nview: iso\nfeature: flange\n"
            "observation: the flange is on the wrong end\n"
            "suggested_fix: move the flange to the required opposite end\n")


class Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        answer = self.answers[min(
            len(self.requests) - 1, len(self.answers) - 1)]
        if isinstance(answer, Exception):
            raise answer
        return ModelResponse(text=answer, input_tokens=100, output_tokens=50)


def plan(count=1):
    steps = [{"title": f"step {index}", "instruction": f"build feature {index}",
              "verify_focus": "valid solid"} for index in range(1, count + 1)]
    return parse_plan_response(json.dumps({"summary": "steps", "steps": steps}), "part0001")


def options(**overrides):
    values = {"enabled": True, "auto_repair": True, "max_repairs_per_step": 1,
              "construction_budget_factor": 1.0, "model": "fake-critic",
              "max_output_tokens": 1000}
    values.update(overrides)
    return values


def run(tmp_path, critic_answers, *, count=1, coder_answers=None, critic_options=None,
        settings_overrides=None, with_critic=True):
    coder = Client(coder_answers or [GOOD] * (count + 1))
    critic = Client(critic_answers)
    settings = agent_settings({"agent": {"model": "fake", "max_attempts": 1}})
    settings.update(settings_overrides or {})
    workspace = tmp_path / "ws"
    result = construct_part(
        "build the required part", "part0001", workspace, coder,
        StubRunner(settings={}, pack_dir=PACK.pack_dir), settings, PACK,
        plan=plan(count), render_views=True,
        critic_client=critic if with_critic else None,
        critic_settings=critic_options or options(auto_repair=False))
    return result, coder, critic, workspace


def serialized(workspace):
    with (workspace / "construct_result.toml").open("rb") as handle:
        return tomllib.load(handle)


def events(workspace):
    return [json.loads(line) for line in
            (workspace / "trace.jsonl").read_text(encoding="utf-8").splitlines()]


def assert_root_matches_active(workspace, revision):
    root = tomllib.loads((workspace / "result.toml").read_text())
    active = tomllib.loads(
        (workspace / "revisions" / revision / "result.toml").read_text())
    assert (workspace / root["step_file"]).read_bytes() == (
        workspace / "revisions" / revision / active["step_file"]).read_bytes()


def test_none_client_makes_no_extra_calls_and_omits_serialization(tmp_path):
    result, coder, critic, workspace = run(tmp_path, [PASS], with_critic=False)
    assert result.passed and len(coder.requests) == 1 and not critic.requests
    assert result.steps[0].critic is None
    assert "critic_status" not in (
        workspace / "construct_result.toml").read_text()


def test_advisory_high_finding_is_serialized_without_repair(tmp_path):
    result, coder, critic, workspace = run(tmp_path, [issue()])
    assert result.passed and len(
        coder.requests) == 1 and len(critic.requests) == 1
    assert result.steps[0].critic["findings"][0]["severity"] == "high"
    step = serialized(workspace)["steps"][0]
    assert step["critic_findings"][0]["feature"] == "flange"
    assert step["critic_repairs"] == 0
    assert "bbox:" in critic.requests[0].prompt
    trace = events(workspace)
    assert sum(event["kind"] == "critic_done" for event in trace) == 1
    assert not [event for event in trace if event["kind"] == "critic_repair"]
    assert "base64" not in json.dumps(
        trace) and "data:image" not in json.dumps(trace)


def test_auto_repair_runs_exactly_once_even_if_followup_still_flags(tmp_path):
    result, coder, critic, workspace = run(
        tmp_path, [issue(), issue()], critic_options=options())
    assert result.passed and result.active_revision == "r0002"
    assert len(coder.requests) == 2 and len(critic.requests) == 2
    assert "Required correction" in coder.requests[1].prompt
    assert result.steps[0].critic["repairs"] == 1
    trace = events(workspace)
    assert sum(event["kind"] == "critic_repair" for event in trace) == 1
    assert sum(event["kind"] == "critic_done" for event in trace) == 2


def test_failed_step1_repair_restores_valid_revision(tmp_path):
    result, _, _, workspace = run(
        tmp_path, [issue()], coder_answers=[GOOD, BAD], critic_options=options())
    assert result.passed and result.active_revision == "r0001"
    assert result.steps[0].revision_id == "r0001"
    assert "restored r0001" in result.steps[0].critic["warning"]
    assert_root_matches_active(workspace, "r0001")


def test_failed_later_step_repair_restores_valid_revision(tmp_path):
    result, coder, critic, workspace = run(
        tmp_path, [PASS, issue()], count=2, coder_answers=[GOOD, GOOD, BAD],
        critic_options=options())
    assert result.passed and result.active_revision == "r0002"
    assert len(coder.requests) == 3 and len(critic.requests) == 2
    assert "restored r0002" in result.steps[1].critic["warning"]
    assert_root_matches_active(workspace, "r0002")


@pytest.mark.parametrize("severity", ["medium", "low"])
def test_medium_and_low_findings_never_trigger_repair(tmp_path, severity):
    result, coder, _, workspace = run(
        tmp_path, [issue(severity)], critic_options=options())
    assert result.passed and result.active_revision == "r0001"
    assert len(coder.requests) == 1 and result.steps[0].critic["repairs"] == 0
    assert not [event for event in events(
        workspace) if event["kind"] == "critic_repair"]


def test_critic_runtime_error_preserves_valid_step(tmp_path):
    result, _, _, workspace = run(tmp_path, [TimeoutError("network timeout")])
    assert result.passed and result.active_revision == "r0001"
    assert result.steps[0].critic["status"] == "error"
    assert "network timeout" in result.steps[0].critic["warning"]
    assert any(event["kind"] ==
               "critic_warning" for event in events(workspace))


def test_budget_cap_skips_critic_without_failing_step(tmp_path):
    result, _, critic, workspace = run(
        tmp_path, [issue()], settings_overrides={
            "max_total_output_tokens": 100, "max_output_tokens": 50})
    assert result.passed and not critic.requests and result.steps[0].critic is None
    assert "critic_status" not in (
        workspace / "construct_result.toml").read_text()
    assert any(event["kind"] == "critic_done" and event["status"] == "warn"
               for event in events(workspace))


def test_repair_feedback_preserves_native_sheetmetal():
    finding = CriticFinding("high", "iso", "flange",
                            "wrong axis", "correct axis")
    text = format_critic_repair_feedback("flanges", (finding,))
    expected = ("Preserve the part's parametric structure and native sheet-metal "
                "bend/flange features (if sheet-metal) so flat-pattern unfolding remains intact.")
    assert expected in text
    assert "FreeCAD" not in text

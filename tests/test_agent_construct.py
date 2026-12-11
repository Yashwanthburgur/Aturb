"""Offline tests for incremental construction through the stub pack."""

import json
import tomllib
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.construct import construct_part
from aturb.agent.construct_plan import parse_plan_response
from aturb.agent.types import ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
BAD = "# STUB: fail=syntax_error\n"
PLAN_JSON = json.dumps({
    "summary": "base then details",
    "steps": [
        {"title": "base", "instruction": "build the base", "verify_focus": "solid"},
        {"title": "holes", "instruction": "add holes", "verify_focus": "holes"},
        {"title": "finish", "instruction": "finish edges", "verify_focus": "edges"},
    ],
})


class _Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


class _Runner(StubRunner):
    def __init__(self):
        super().__init__(settings={}, pack_dir=STUB_PACK.pack_dir)
        self.calls = 0

    def build(self, request):
        self.calls += 1
        return super().build(request)


def _settings(**overrides):
    settings = agent_settings({"agent": {"model": "fake", "max_attempts": 1}})
    settings.update(overrides)
    return settings


def _plan(count=3):
    data = json.loads(PLAN_JSON)
    data["steps"] = data["steps"][:count]
    return parse_plan_response(json.dumps(data), "part0001")


def test_happy_path_three_steps(tmp_path):
    client = _Client([PLAN_JSON, GOOD, GOOD, GOOD])
    runner = _Runner()
    result = construct_part("build a plate", "part0001", tmp_path / "ws", client,
                            runner, _settings(), STUB_PACK, render_views=False)
    assert result.passed and result.steps_completed == 3
    assert result.active_revision == "r0003"
    assert (tmp_path / "ws" / "plan.toml").is_file()
    assert (tmp_path / "ws" / "construct_result.toml").is_file()
    with (tmp_path / "ws" / "construct_result.toml").open("rb") as handle:
        assert tomllib.load(handle)["passed"] is True
    assert result.input_tokens == 400 and result.output_tokens == 200
    assert [step.revision_id for step in result.steps] == [
        "r0001", "r0002", "r0003"]
    assert all(step.output_tokens_ratio == 50 / 8000 for step in result.steps)
    assert all(step.source_lines == 3 for step in result.steps)
    root_manifest = tomllib.loads(
        (tmp_path / "ws" / "result.toml").read_text())
    active_dir = tmp_path / "ws" / "revisions" / "r0003"
    active_manifest = tomllib.loads((active_dir / "result.toml").read_text())
    assert root_manifest["prompt_version"] == active_manifest["prompt_version"]
    assert (tmp_path / "ws" / root_manifest["step_file"]).read_bytes() == (
        active_dir / active_manifest["step_file"]).read_bytes()


def test_mid_build_failure_preserves_last_verified_revision(tmp_path):
    client = _Client([PLAN_JSON, GOOD, BAD, GOOD])
    result = construct_part("build a plate", "part0001", tmp_path / "ws", client,
                            _Runner(), _settings(), STUB_PACK, render_views=False)
    assert not result.passed and result.steps_completed == 1
    assert result.failed_step == "step_02" and result.active_revision == "r0001"
    assert len(client.requests) == 3
    assert len(result.steps) == 2


def test_supplied_plan_skips_planner(tmp_path):
    client = _Client([GOOD, GOOD])
    result = construct_part("build a plate", "part0001", tmp_path / "ws", client,
                            _Runner(), _settings(), STUB_PACK, plan=_plan(2),
                            render_views=False)
    assert result.passed and result.steps_completed == 2
    assert len(client.requests) == 2
    assert result.active_revision == "r0002"


def test_plan_only_calls_planner_once_and_no_runner(tmp_path):
    client = _Client([PLAN_JSON])
    runner = _Runner()
    result = construct_part("build a plate", "part0001", tmp_path / "ws", client,
                            runner, _settings(), STUB_PACK, plan_only=True,
                            render_views=False)
    assert result.passed and result.status == "planned"
    assert result.stop_reason == "plan_only"
    assert len(client.requests) == 1 and runner.calls == 0
    assert (tmp_path / "ws" / "plan.toml").is_file()
    assert (tmp_path / "ws" / "construct_result.toml").is_file()


def test_planner_question_stops_cleanly(tmp_path):
    client = _Client(["ASK: which size?"])
    runner = _Runner()
    result = construct_part("build", "part0001", tmp_path / "ws", client, runner,
                            _settings(), STUB_PACK, render_views=False)
    assert not result.passed and result.stop_reason == "question"
    assert runner.calls == 0


def test_step_question_stops_cleanly(tmp_path):
    client = _Client([PLAN_JSON, "ASK: clarify the base"])
    runner = _Runner()
    result = construct_part("build", "part0001", tmp_path / "ws", client, runner,
                            _settings(), STUB_PACK, render_views=False)
    assert not result.passed and result.stop_reason == "question"
    assert result.failed_step == "step_01" and runner.calls == 0


def test_step_prompts_do_not_leak_full_requirement(tmp_path):
    sentinel = "SENTINEL_REQUIREMENT_ONLY_9f3a2b"
    requirement = f"build a plate {sentinel} with hidden details"
    client = _Client([PLAN_JSON, GOOD, GOOD, GOOD])
    result = construct_part(requirement, "part0001", tmp_path / "ws", client,
                            _Runner(), _settings(), STUB_PACK, render_views=False)
    assert result.passed
    step_one_prompt = client.requests[1].prompt
    step_two_prompt = client.requests[2].prompt
    assert sentinel not in step_one_prompt
    assert sentinel not in step_two_prompt
    assert "build the base" in step_one_prompt
    assert "add holes" in step_two_prompt
    assert "Deferred steps (titles only)" in step_one_prompt
    assert "Deferred (do NOT add them yet)" in step_two_prompt


def test_render_views_flag_is_forwarded(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("aturb.agent.generate.render_workspace_views",
                        lambda workspace, step, settings: seen.append(settings) or ({}, ()))
    result = construct_part("build", "part0001", tmp_path / "ws", _Client([GOOD]),
                            _Runner(), _settings(), STUB_PACK, plan=_plan(1),
                            render_views=False)
    assert result.passed and seen and seen[0]["render_views"] is False


def test_construct_refuses_a_workspace_with_existing_history(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "history.toml").write_text(
        'active_revision = "r0001"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="history"):
        construct_part("build", "part0001", workspace, _Client([GOOD]),
                       _Runner(), _settings(), STUB_PACK, render_views=False)

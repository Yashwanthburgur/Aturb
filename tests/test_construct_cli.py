"""Offline tests for the construct command-line entry point."""

import json
from argparse import Namespace

import pytest

from aturb.agent.construct_cli import run_construct_command
from aturb.agent.construct_plan import parse_plan_response, save_plan
from aturb.agent.types import ModelResponse
from aturb.cli import main
from aturb.packs import default_packs_root

PLAN_JSON = json.dumps({
    "summary": "base then details",
    "steps": [
        {"title": "base", "instruction": "build the base", "verify_focus": "solid"},
        {"title": "holes", "instruction": "add holes", "verify_focus": "holes"},
    ],
})
GOOD = "# Units: millimetres\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
BAD = "# STUB: fail=syntax_error\n"
CFG = {"active_pack": "stub", "timeouts": {"build_s": 60},
       "agent": {"model": "fake", "max_attempts": 1}}


class _Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


def _args(tmp_path, **overrides):
    values = dict(prompt="build a plate", prompt_file=None, part_id="part0001",
                  out=tmp_path / "ws", config=None, plan_only=False, plan_file=None,
                  max_steps=8, no_render=True)
    values.update(overrides)
    return Namespace(**values)


def test_construct_help_exits_zero():
    with pytest.raises(SystemExit) as excinfo:
        main(["construct", "--help"])
    assert excinfo.value.code == 0


def test_main_dispatches_construct(monkeypatch, tmp_path):
    monkeypatch.setattr("aturb.agent.construct_cli.run_construct_command",
                        lambda *args: 0)
    assert main(["construct", "--prompt", "x", "--out", str(tmp_path)]) == 0


def test_missing_prompt_is_usage_error(tmp_path):
    args = _args(tmp_path, prompt=None)
    assert run_construct_command(
        args, CFG, default_packs_root(), _Client([])) == 2


def test_plan_only(tmp_path):
    client = _Client([PLAN_JSON])
    args = _args(tmp_path, plan_only=True)
    assert run_construct_command(args, CFG, default_packs_root(),
                                 lambda settings: client) == 0
    assert (tmp_path / "ws" / "plan.toml").is_file()
    assert len(client.requests) == 1


def test_plan_file_executes_deterministically(tmp_path):
    plan = parse_plan_response(PLAN_JSON, "part0001")
    plan_path = save_plan(plan, tmp_path / "plan.toml")
    client = _Client([GOOD, GOOD])
    args = _args(tmp_path, plan_file=plan_path)
    assert run_construct_command(args, CFG, default_packs_root(),
                                 lambda settings: client) == 0
    assert len(client.requests) == 2


def test_failing_run_returns_one(tmp_path):
    client = _Client([PLAN_JSON, BAD])
    args = _args(tmp_path)
    assert run_construct_command(args, CFG, default_packs_root(),
                                 lambda settings: client) == 1

"""Offline and real-backend checks for the multi-step edit chain tasks."""

from __future__ import annotations

from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.revisions import (
    active_revision_dir,
    load_history,
    read_manifest,
    read_part_source,
    rollback_revision,
)
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.config import active_pack, load_config, timeout_s
from aturb.evals.chain_runner import run_chain_task
from aturb.evals.chain_task import load_chain_task
from aturb.evals.edit_expect import param_expectations
from aturb.evals.edit_grade import grade_edit, load_expected_edit
from aturb.evals.edit_task import EditTask
from aturb.packs import default_packs_root, discover, load_runner
from tools.make_chain_expectations import CHAIN_GENERATED_HEADER

REPO_ROOT = Path(__file__).resolve().parents[1]
CHAINS_DIR = REPO_ROOT / "evals" / "chains"
TASKS_DIR = REPO_ROOT / "evals" / "tasks"
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
CHAIN_DIRS = tuple(sorted(
    path for path in CHAINS_DIR.glob("*")
    if path.is_dir() and (path / "chain.toml").is_file()))
MIN_CHAINS = 3  # starting default
EXPECTED_STEPS = 8
EXPECTED_STEPS_BY_CHAIN = {
    "plate_long_20": 20,
    "hub_long_50": 50,
}
FORBIDDEN_CAD_TOKENS = (
    "freecad", "partdesign", "sketcher", "solidworks", "fusion", "onshape",
    "openscad", "fcstd",
)


class _FakeClient:
    """Answer each model request with the next cumulative reference source."""

    def __init__(self, answers: list[str]):
        self.answers = list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(
            text=self.answers[index], input_tokens=100, output_tokens=50)


def _backend():
    """Return the runner, manifest and timeout of the configured real pack."""
    if not LOCAL_CONFIG.is_file():
        pytest.skip("the local FreeCAD configuration is not on this machine")
    cfg = load_config(LOCAL_CONFIG)
    root = default_packs_root()
    manifests = discover(root)
    name = active_pack(cfg)
    return load_runner(name, cfg, root), manifests[name], timeout_s(cfg)


@pytest.fixture
def freecad_env():
    """Provide the same real-backend environment as the edit task suite."""
    return _backend()


def _lf_bytes(path: Path) -> bytes:
    """Return file bytes with every supported newline spelling normalized to LF."""
    return path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _oracle_file(chain, step) -> Path:
    """Return the cumulative reference source of one chain step."""
    return step.step_dir / "oracle" / chain.seed_part.name


def _expected_steps(chain_id: str) -> int:
    """Return the expected step count for a committed evaluation chain."""
    return EXPECTED_STEPS_BY_CHAIN.get(chain_id, EXPECTED_STEPS)


def test_chain_suite_has_minimum_count():
    """The evaluation suite contains the required number of chains."""
    assert len(CHAIN_DIRS) >= MIN_CHAINS


@pytest.mark.parametrize("chain_dir", CHAIN_DIRS, ids=lambda path: path.name)
def test_chain_manifest_and_step_count(chain_dir):
    """Every manifest loads, names its folder and matches its step count."""
    chain = load_chain_task(chain_dir)

    assert chain.chain_id == chain_dir.name
    assert len(chain.steps) == _expected_steps(chain.chain_id)


@pytest.mark.parametrize("chain_dir", CHAIN_DIRS, ids=lambda path: path.name)
def test_chain_seed_matches_eval_task_source(chain_dir):
    """Every chain seed is a verbatim LF copy of its generation task part."""
    chain = load_chain_task(chain_dir)
    matches = tuple(TASKS_DIR.glob(f"*/project/parts/{chain.seed_part.name}"))

    assert len(matches) == 1
    assert _lf_bytes(chain.seed_part) == _lf_bytes(matches[0])


@pytest.mark.parametrize("chain_dir", CHAIN_DIRS, ids=lambda path: path.name)
def test_chain_text_is_neutral_and_isolated(chain_dir):
    """Public chain text names no design system and leaks no answer locations."""
    chain = load_chain_task(chain_dir)
    paths = [chain_dir / "chain.toml"]
    paths.extend(step.instruction_file for step in chain.steps)

    for path in paths:
        text = path.read_text(encoding="utf-8").lower()
        for token in FORBIDDEN_CAD_TOKENS:
            assert token not in text, f"{path} names {token}"
    for step in chain.steps:
        instruction = step.instruction_file.read_text(encoding="utf-8").lower()
        assert "expected_edit.toml" not in instruction
        assert "oracle/" not in instruction


@pytest.mark.parametrize("chain_dir", CHAIN_DIRS, ids=lambda path: path.name)
def test_chain_expectations_are_fresh_and_valid(chain_dir):
    """Every generated expectation matches its preceding and current sources."""
    chain = load_chain_task(chain_dir)
    previous_source = chain.seed_part.read_text(encoding="utf-8")

    for step in chain.steps:
        text = step.expected_file.read_text(encoding="utf-8")
        expected = load_expected_edit(step.expected_file)
        oracle_file = _oracle_file(chain, step)
        assert text.startswith(CHAIN_GENERATED_HEADER)
        assert expected["part_id"] == chain.part_id
        assert oracle_file.is_file()
        oracle_source = oracle_file.read_text(encoding="utf-8")
        assert param_expectations(previous_source, oracle_source) == (
            expected["changed_params"], expected["unchanged_params"])
        previous_source = oracle_source


@pytest.mark.freecad
@pytest.mark.parametrize("chain_dir", CHAIN_DIRS, ids=lambda path: path.name)
def test_chain_oracle_passes_and_noop_fails(chain_dir, tmp_path, freecad_env):
    """All cumulative references pass and every rolled-back parent is rejected."""
    chain = load_chain_task(chain_dir)
    runner, pack, seconds = freecad_env
    settings = agent_settings({"agent": {"model": "oracle"}})
    settings["max_attempts"] = 1
    answers = [
        _oracle_file(chain, step).read_text(encoding="utf-8")
        for step in chain.steps
    ]
    oracle_client = _FakeClient(answers)
    record = run_chain_task(
        chain, tmp_path / "results", oracle_client, runner, settings, pack,
        timeout_s=seconds)

    expected = _expected_steps(chain.chain_id)
    assert record.passed is True
    assert record.score == 1.0
    assert record.steps_passed == expected
    assert record.total_steps == expected
    assert record.first_failed_step == ""
    assert record.stop_reason == "completed"
    for step_record in record.steps:
        assert step_record.passed is True
        assert step_record.score == 1.0
        assert step_record.drifted_params == ()

    history = load_history(record.workspace_dir)
    by_id = {entry.id: entry for entry in history.revisions}
    for index, step in enumerate(chain.steps):
        parent_id = by_id[record.steps[index].revision_id].parent
        assert parent_id == f"r{index + 1:04d}"
        rollback_revision(record.workspace_dir, parent_id)
        revision_dir = active_revision_dir(record.workspace_dir)
        manifest = read_manifest(revision_dir / "result.toml")
        parent_source = read_part_source(revision_dir, manifest)
        step_task = EditTask(
            task_id=step.step_id,
            part_id=chain.part_id,
            name=chain.name,
            description=chain.description,
            seed_part=chain.seed_part,
            instruction_file=step.instruction_file,
            task_dir=step.step_dir,
        )
        grade = grade_edit(
            step_task, record.workspace_dir, expected_path=step.expected_file,
            seed_source=parent_source)
        assert grade.passed is False
        assert grade.score < 1.0

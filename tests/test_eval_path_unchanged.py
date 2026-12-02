"""The guard that the evaluation path never asks for an approval.

The evaluation path is not interactive: it builds, scores and promotes. The
guard reads the source of the evaluation and the assembly packages and refuses
a call that asks for an approval, and it runs the path to show that the
promotion is unchanged.
"""

from __future__ import annotations

import ast
import shutil
from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import load_history
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.assembly.agent import edit_assembly
from aturb.assembly.revisions import load_assembly_history
from aturb.evals.result import OK
from aturb.evals.runner import run_task
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
TASK_DIR = REPO_ROOT / "evals" / "tasks" / "plate_2holes"
PACKAGES = ("aturb/evals", "aturb/assembly")
PART_ID = "part0001"
GOOD = ("# --- PARAMS ---\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
        "# --- END PARAMS ---\n")
CHANGED = ("# --- PARAMS ---\nLENGTH_MM = 130.0\nWIDTH_MM = 60.0\n"
           "# --- END PARAMS ---\n")
PART_TEXT = ("# --- PARAMS ---\nPLATE_LENGTH_MM = 120.0\n"
             "PLATE_WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
UPDATED_TEXT = "# updated part\n"
INSTRUCTION = "Make the plate longer"
MANIFEST = """
assembly_id = "asm0001"
name = "Two plates"
[[components]]
name = "plate"
part_id = "plt0001"
position = [0.0, 0.0, 0.0]
[[components]]
name = "plate_top"
part_id = "plt0002"
position = [0.0, 0.0, 6.0]
[[mates]]
part_a = "plate"
part_b = "plate_top"
min_clearance_mm = 0.5
max_clearance_mm = 1.5
"""


class _FakeClient:
    """A model client that answers with canned candidates."""

    def __init__(self, answers: list[str] | None = None):
        self.answers = list(answers) if answers else [CHANGED]
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(
            text=self.answers[index], input_tokens=100, output_tokens=50)


def _runner() -> StubRunner:
    """Return the runner of the stub pack."""
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings() -> dict:
    """Return the agent settings of the tests."""
    return agent_settings({"agent": {"model": "fake-model"}})


def _block(part_id: str, source: str) -> str:
    """Return one answer that updates one part of an assembly."""
    return (f"# === PART: {part_id} ===\n{source}"
            f"# === END PART: {part_id} ===\n")


def _assembly_project(tmp_path: Path) -> Path:
    """Write a project with two stub parts and one assembly manifest."""
    project = tmp_path / "project"
    (project / "parts").mkdir(parents=True)
    (project / "parts" / "plt0001_base_plate.stub").write_text(
        PART_TEXT, encoding="utf-8")
    (project / "parts" / "plt0002_top_plate.stub").write_text(
        PART_TEXT, encoding="utf-8")
    (project / "assemblies").mkdir(parents=True)
    (project / "assemblies" / "asm0001.toml").write_text(
        MANIFEST, encoding="utf-8")
    return project


def _is_edit_part(call: ast.Call) -> bool:
    """True when a call is a call of the edit of a part."""
    func = call.func
    if isinstance(func, ast.Name):
        return func.id == "edit_part"
    return isinstance(func, ast.Attribute) and func.attr == "edit_part"


def _is_true(node: ast.expr) -> bool:
    """True when an expression is the literal True."""
    return isinstance(node, ast.Constant) and node.value is True


def test_the_evaluation_path_never_asks_for_an_approval():
    """No package of the evaluation path passes require_approval."""
    offenders = []
    for package in PACKAGES:
        for path in sorted((REPO_ROOT / package).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not _is_edit_part(node):
                    continue
                for keyword in node.keywords:
                    if keyword.arg == "require_approval" and _is_true(
                            keyword.value):
                        offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_the_evaluation_path_never_names_the_approval():
    """The source of the evaluation path never names the approval."""
    for package in PACKAGES:
        for path in sorted((REPO_ROOT / package).rglob("*.py")):
            assert "require_approval" not in path.read_text(encoding="utf-8")


def test_an_edit_without_the_approval_still_promotes(tmp_path):
    """The default of the edit is the promotion, as it was."""
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(
            [GOOD]), _runner(), _settings(),
        STUB_PACK, timeout_s=60, part_id=PART_ID)
    write_generate_manifest(result)
    assert result.status == "ok", result.error

    edit = edit_part(workspace, INSTRUCTION, _FakeClient(), _runner(),
                     _settings(), STUB_PACK, timeout_s=60)

    assert edit.status == "ok" and edit.promoted is True
    assert load_history(workspace).active_revision == "r0002"


def test_a_stubbed_eval_task_still_passes(tmp_path):
    """A task of the evaluation set is built and scored as it was."""
    folder = tmp_path / "plate_2holes"
    shutil.copytree(TASK_DIR, folder, ignore=shutil.ignore_patterns("out"))

    result = run_task(folder, _runner(), 60)

    assert result.status == OK
    assert result.score == 1.0


def test_a_stubbed_assembly_edit_still_promotes(tmp_path):
    """An assembly edit is promoted and never waits for an approval."""
    project = _assembly_project(tmp_path)
    client = _FakeClient([_block("plt0002", UPDATED_TEXT)])

    result = edit_assembly(
        project, project / "assemblies" / "asm0001.toml", INSTRUCTION,
        client=client, runner=_runner(), settings={"model": "test-model"},
        record_revision=True)

    assert result.status == "ok" and result.promoted is True
    history = load_assembly_history(
        project / "out" / "assemblies" / "asm0001")
    assert history is not None
    assert history["active_revision"] == result.revision_id
    assert all(entry["status"] != "pending"
               for entry in history["revisions"])

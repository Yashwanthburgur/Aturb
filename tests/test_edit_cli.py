"""Tests for the edit, approval and history commands of the command line.

The offline suite uses the stub pack and a canned client, so it never calls a
model and never needs a design system. The commands are run through the real
entry point of the command line, so the registration of the subcommands and
the dispatch of the commands are part of what is tested.
"""

from __future__ import annotations

from pathlib import Path

from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.revisions import load_history
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.cli import main
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
PART_ID = "part0001"
GOOD = ("# --- PARAMS ---\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n"
        "# --- END PARAMS ---\n")
CHANGED = ("# --- PARAMS ---\nLENGTH_MM = 130.0\nWIDTH_MM = 60.0\n"
           "# --- END PARAMS ---\n")
BAD = "# STUB: fail=syntax_error\n"
INSTRUCTION = "Make the plate longer"
LONG_INSTRUCTION = ("Make the plate longer and also a little wider and a "
                    "little thicker too")
CONFIG = """\
active_pack = "stub"

[timeouts]
build_s = 60

[agent]
model = "fake-model"
"""


class _FakeClient:
    """A model client that answers with a canned candidate."""

    def __init__(self, answer: str = CHANGED):
        self.answer = answer
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(text=self.answer, input_tokens=100, output_tokens=50)


def _runner() -> StubRunner:
    """Return the runner of the stub pack."""
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings() -> dict:
    """Return the agent settings of the tests."""
    return {"model": "fake-model", "max_attempts": 3}


def _config(tmp_path: Path) -> Path:
    """Write the configuration of the tests and return its path."""
    path = tmp_path / "aturb.toml"
    path.write_text(CONFIG, encoding="utf-8")
    return path


def _workspace(tmp_path: Path) -> Path:
    """Build a plain workspace with the stub pack."""
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(GOOD), _runner(), _settings(),
        STUB_PACK, timeout_s=60, part_id=PART_ID)
    write_generate_manifest(result)
    assert result.status == "ok", result.error
    return workspace


def _client(monkeypatch, answer: str = CHANGED) -> _FakeClient:
    """Make the command line use a canned model client."""
    client = _FakeClient(answer)
    monkeypatch.setattr("aturb.cli._model_client", lambda settings: client)
    return client


def _edit(workspace: Path, config: Path, instruction: str = INSTRUCTION,
          *extra: str) -> int:
    """Run the edit command of the command line."""
    return main(["edit", str(workspace), instruction, "--config", str(config),
                 *extra])


def _seed(tmp_path: Path, config: Path, *extra: str,
          name: str = "plt0001_base_plate.py", text: str = GOOD) -> int:
    """Write a part file and run the seed command of the command line."""
    part_file = tmp_path / name
    part_file.write_text(text, encoding="utf-8")
    return main(["seed", str(part_file), "--out", str(tmp_path / "workspace"),
                 "--config", str(config), *extra])


def test_the_edit_command_waits_for_the_approval(tmp_path, monkeypatch, capsys):
    """The edit command leaves the revision pending and prints the report."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    code = _edit(workspace, config)
    out = capsys.readouterr().out
    assert code == 0
    assert "revision: r0002" in out
    assert "status: pending" in out
    assert "Changed parameters:" in out
    history = load_history(workspace)
    assert history.active_revision == "r0001"
    assert history.revisions[-1].status == "pending"


def test_the_edit_command_promotes_with_auto_approve(
        tmp_path, monkeypatch, capsys):
    """The auto-approve flag promotes the candidate at once."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    code = _edit(workspace, config, INSTRUCTION, "--auto-approve")
    out = capsys.readouterr().out
    assert code == 0
    assert "status: ok" in out
    assert load_history(workspace).active_revision == "r0002"


def test_the_edit_command_reports_a_failed_edit(tmp_path, monkeypatch, capsys):
    """A candidate that did not verify is an error of the command."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch, BAD)
    code = _edit(workspace, config)
    out = capsys.readouterr().out
    assert code == 1
    assert "status: error" in out
    assert "Error:" in out
    assert load_history(workspace).active_revision == "r0001"


def test_the_edit_command_refuses_a_second_edit(tmp_path, monkeypatch, capsys):
    """A pending revision blocks the next edit."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    client = _client(monkeypatch)
    assert _edit(workspace, config) == 0
    capsys.readouterr()
    code = _edit(workspace, config)
    captured = capsys.readouterr()
    assert code == 2
    assert "waiting for approval" in captured.err + captured.out
    assert len(client.requests) == 1


def test_the_approve_command_promotes_the_pending_revision(
        tmp_path, monkeypatch, capsys):
    """The approve command makes the pending revision the active one."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config) == 0
    capsys.readouterr()
    code = main(["approve", str(workspace), "r0002"])
    out = capsys.readouterr().out
    assert code == 0
    assert "r0002" in out
    history = load_history(workspace)
    assert history.active_revision == "r0002"
    assert history.revisions[-1].status == "ok"


def test_the_approve_command_refuses_a_revision_that_is_not_pending(
        tmp_path, monkeypatch, capsys):
    """Only a pending revision can be approved."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config) == 0
    capsys.readouterr()
    code = main(["approve", str(workspace), "r0001"])
    assert code == 2
    assert "error" in capsys.readouterr().err


def test_the_reject_command_keeps_the_active_revision(
        tmp_path, monkeypatch, capsys):
    """The reject command marks the revision and moves nothing."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config) == 0
    capsys.readouterr()
    code = main(["reject", str(workspace), "r0002"])
    out = capsys.readouterr().out
    assert code == 0
    assert "r0002" in out
    history = load_history(workspace)
    assert history.active_revision == "r0001"
    assert history.revisions[-1].status == "rejected"
    assert (workspace / "revisions" / "r0002").is_dir()


def test_the_reject_command_refuses_a_revision_that_is_not_pending(
        tmp_path, monkeypatch, capsys):
    """Only a pending revision can be rejected."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config) == 0
    capsys.readouterr()
    code = main(["reject", str(workspace), "r0001"])
    assert code == 2
    assert "error" in capsys.readouterr().err


def test_the_history_command_prints_one_line_per_revision(
        tmp_path, monkeypatch, capsys):
    """The history command marks the active revision and cuts the instruction."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config, LONG_INSTRUCTION) == 0
    capsys.readouterr()
    code = main(["history", str(workspace)])
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert len(lines) == 2
    assert lines[0].startswith("* r0001")
    assert lines[1].startswith("  r0002")
    assert "pending" in lines[1]
    assert LONG_INSTRUCTION[:60] in lines[1]
    assert LONG_INSTRUCTION not in lines[1]


def test_the_history_command_refuses_a_missing_workspace(tmp_path, capsys):
    """A workspace without a history is an error of the command."""
    code = main(["history", str(tmp_path / "nowhere")])
    assert code == 2
    assert "error" in capsys.readouterr().err


def test_the_rollback_command_selects_an_earlier_revision(
        tmp_path, monkeypatch, capsys):
    """The rollback command makes an earlier revision the active one."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config, INSTRUCTION, "--auto-approve") == 0
    capsys.readouterr()
    code = main(["rollback", str(workspace), "r0001"])
    out = capsys.readouterr().out
    assert code == 0
    assert "r0001" in out
    assert load_history(workspace).active_revision == "r0001"


def test_the_rollback_command_is_blocked_by_a_pending_revision(
        tmp_path, monkeypatch, capsys):
    """A pending revision blocks the rollback."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config) == 0
    capsys.readouterr()
    code = main(["rollback", str(workspace), "r0001"])
    assert code == 2
    assert "error" in capsys.readouterr().err


def test_the_rollback_command_refuses_an_unknown_revision(
        tmp_path, monkeypatch, capsys):
    """A revision that is not in the history cannot be selected."""
    workspace = _workspace(tmp_path)
    config = _config(tmp_path)
    _client(monkeypatch)
    assert _edit(workspace, config, INSTRUCTION, "--auto-approve") == 0
    capsys.readouterr()
    code = main(["rollback", str(workspace), "r9999"])
    assert code == 2
    assert "error" in capsys.readouterr().err


def test_the_seed_command_derives_the_part_id(tmp_path, capsys):
    """The seed command takes the part ID from the name of the part file."""
    config = _config(tmp_path)
    code = _seed(tmp_path, config)
    out = capsys.readouterr().out
    assert code == 0
    assert "seeded plt0001" in out
    assert "active revision: r0001" in out
    assert load_history(tmp_path / "workspace").active_revision == "r0001"


def test_the_seed_command_takes_an_explicit_part_id(tmp_path, capsys):
    """The --part-id flag wins over the name of the part file."""
    config = _config(tmp_path)
    code = _seed(tmp_path, config, "--part-id", "custom01")
    out = capsys.readouterr().out
    assert code == 0
    assert "seeded custom01" in out


def test_the_seed_command_uses_the_stem_without_an_underscore(tmp_path, capsys):
    """A part file without an underscore gives the whole stem."""
    config = _config(tmp_path)
    code = _seed(tmp_path, config, name="plate.py")
    out = capsys.readouterr().out
    assert code == 0
    assert "seeded plate" in out


def test_the_seed_command_refuses_an_input_error(tmp_path, capsys):
    """A missing part file and a bad configuration are input errors."""
    config = _config(tmp_path)
    missing = main(["seed", str(tmp_path / "nowhere.py"), "--out",
                    str(tmp_path / "workspace"), "--config", str(config)])
    assert missing == 2
    assert "error" in capsys.readouterr().err
    bad = tmp_path / "bad.toml"
    bad.write_text("active_pack = \n", encoding="utf-8")
    assert _seed(tmp_path, bad) == 2


def test_the_seed_command_reports_a_failed_build(tmp_path, capsys):
    """A build that fails is an error of the command."""
    config = _config(tmp_path)
    code = _seed(tmp_path, config, text=BAD)
    out = capsys.readouterr().out
    assert code == 1
    assert "seed failed" in out

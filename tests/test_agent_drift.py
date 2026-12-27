"""Tests for the advisory drift warnings of the edit change report."""

from __future__ import annotations

from pathlib import Path

from aturb.agent.change_report import ChangeReport, format_change_report
from aturb.agent.config import agent_settings
from aturb.agent.drift import drift_warnings
from aturb.agent.edit import edit_part
from aturb.agent.generate import generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
GOOD = ("# Units: millimetres\n# --- PARAMS ---\n"
        "LENGTH_MM = 120.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n")
CHANGED = ("# Units: millimetres\n# --- PARAMS ---\n"
           "LENGTH_MM = 130.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n")
INSTRUCTION = "Make both holes 12 mm"


class _FakeClient:
    def __init__(self, answers=GOOD):
        self.answers = [answers] if isinstance(answers, str) else list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100, output_tokens=50)


def _settings():
    return agent_settings({"agent": {"model": "fake-model"}})


def _workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "workspace"
    result = generate_part(
        "Build a plate", workspace, _FakeClient(GOOD),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, part_id="part0001")
    write_generate_manifest(result)
    assert result.status == "ok", result.error
    return workspace


def test_mentioned_by_name_token_is_not_flagged():
    report = ChangeReport(param_changes=(("HOLE_DIA_MM", "10.0", "8.0"),))
    assert drift_warnings(report, "Make both holes 8 mm") == ()


def test_mentioned_by_integer_value_is_not_flagged():
    report = ChangeReport(param_changes=(("THICKNESS_MM", "5.0", "8.0"),))
    assert drift_warnings(report, "Set it to 8") == ()


def test_non_float_value_is_handled_without_raising():
    report = ChangeReport(
        param_changes=(("HOLES", "((60.0, -19.0), (60.0, 19.0))",
                        "((60.0, -19.0), (60.0, 19.0))"),))
    result = drift_warnings(report, "Make both holes 8 mm")
    assert isinstance(result, tuple)


def test_unmentioned_parameter_is_flagged_only():
    report = ChangeReport(param_changes=(
        ("HOLE_DIA_MM", "10.0", "12.0"),
        ("LENGTH_MM", "120.0", "130.0"),
    ))
    warnings = drift_warnings(report, "Make both holes 12 mm")
    assert len(warnings) == 1
    assert "LENGTH_MM" in warnings[0]
    assert "HOLE_DIA_MM" not in warnings[0]


def test_unit_tokens_do_not_suppress_a_warning():
    report = ChangeReport(param_changes=(("WIDTH_MM", "60.0", "70.0"),))
    warnings = drift_warnings(report, "Change thickness to 8 mm")
    assert len(warnings) == 1
    assert "WIDTH_MM" in warnings[0]


def test_drift_warnings_appear_in_report_and_do_not_block_promotion(tmp_path):
    workspace = _workspace(tmp_path)
    result = edit_part(
        workspace, INSTRUCTION, _FakeClient(CHANGED),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, require_approval=False)
    assert result.status == "ok"
    assert result.promoted is True
    assert result.change_report is not None
    assert any("LENGTH_MM" in w for w in result.change_report.warnings)
    report_text = format_change_report(result.change_report)
    assert "LENGTH_MM" in report_text
    report_path = workspace / "revisions" / \
        result.revision_id / "change_report.toml"
    assert report_path.is_file()
    assert "LENGTH_MM" in report_path.read_text(encoding="utf-8")


def test_declared_coupled_param_is_classified_not_flagged():
    from aturb.agent.drift import DriftConfig, classify_drift

    cfg = DriftConfig(coupled={"THICKNESS_MM": (
        "RELIEF_WIDTH_MM", "BEND_RADIUS_MM")})
    report = ChangeReport(param_changes=(
        ("THICKNESS_MM", "2.0", "3.0"),
        ("RELIEF_WIDTH_MM", "1.0", "1.5"),
        ("LENGTH_MM", "120.0", "130.0"),
    ))
    advisories = classify_drift(
        report, "Increase thickness to 3 mm", config=cfg)
    by_param = {item.param: item for item in advisories}
    assert set(by_param) == {"RELIEF_WIDTH_MM", "LENGTH_MM"}
    assert by_param["RELIEF_WIDTH_MM"].kind == "coupled_declared"
    assert by_param["RELIEF_WIDTH_MM"].driver == "THICKNESS_MM"
    assert by_param["LENGTH_MM"].kind == "drift"
    warnings = drift_warnings(report, "Increase thickness to 3 mm", config=cfg)
    assert len(warnings) == 1
    assert "LENGTH_MM" in warnings[0]
    assert "RELIEF_WIDTH_MM" not in warnings[0]


def test_transitive_declared_coupling_follows_chain():
    from aturb.agent.drift import DriftConfig, classify_drift

    cfg = DriftConfig(coupled={
        "THICKNESS_MM": ("BEND_RADIUS_MM",),
        "BEND_RADIUS_MM": ("RELIEF_WIDTH_MM",),
    })
    report = ChangeReport(param_changes=(
        ("THICKNESS_MM", "2.0", "4.0"),
        ("RELIEF_WIDTH_MM", "1.0", "2.0"),
    ))
    advisories = classify_drift(report, "Set thickness to 4 mm", config=cfg)
    assert len(advisories) == 1
    assert advisories[0].param == "RELIEF_WIDTH_MM"
    assert advisories[0].kind == "coupled_declared"
    assert advisories[0].driver == "THICKNESS_MM"
    assert drift_warnings(report, "Set thickness to 4 mm", config=cfg) == ()


def test_rhs_param_expression_dependency_is_classified_coupled():
    from aturb.agent.drift import classify_drift

    before = (
        "# --- PARAMS ---\n"
        "BOX_LENGTH_MM = 100.0\n"
        "WALL_MM = 6.0\n"
        "CAVITY_SPAN_MM = BOX_LENGTH_MM - 2 * WALL_MM\n"
        "# --- END PARAMS ---\n"
    )
    report = ChangeReport(param_changes=(
        ("BOX_LENGTH_MM", "100.0", "120.0"),
        ("CAVITY_SPAN_MM", "88.0", "108.0"),
    ))
    advisories = classify_drift(
        report, "Change box length to 120 mm", before_source=before,
    )
    assert len(advisories) == 1
    assert advisories[0].param == "CAVITY_SPAN_MM"
    assert advisories[0].kind == "coupled_declared"
    assert advisories[0].driver == "BOX_LENGTH_MM"
    assert drift_warnings(
        report, "Change box length to 120 mm", before_source=before,
    ) == ()


def test_load_workspace_drift_config_reads_and_merges_files(tmp_path: Path):
    from aturb.agent.drift import load_workspace_drift_config

    (tmp_path / "aturb.toml").write_text(
        '[drift.coupled]\nTHICKNESS_MM = ["RELIEF_WIDTH_MM"]\n',
        encoding="utf-8",
    )
    (tmp_path / "drift.toml").write_text(
        '[drift.coupled]\nTHICKNESS_MM = ["BEND_RADIUS_MM"]\n',
        encoding="utf-8",
    )
    cfg = load_workspace_drift_config(tmp_path)
    assert cfg.coupled == {"THICKNESS_MM": (
        "RELIEF_WIDTH_MM", "BEND_RADIUS_MM")}
    assert load_workspace_drift_config(tmp_path / "missing").coupled == {}


def test_drift_advisory_round_trip():
    from aturb.agent.drift import DriftAdvisory

    item = DriftAdvisory(
        param="RELIEF_WIDTH_MM", before="1.0", after="1.5",
        kind="coupled_declared", driver="THICKNESS_MM",
        message="RELIEF_WIDTH_MM changed (1.0 -> 1.5) as a coupled parameter of THICKNESS_MM",
    )
    assert DriftAdvisory.from_dict(item.to_dict()) == item


def test_edit_part_persists_coupled_advisories_and_excludes_from_warnings(tmp_path):
    from aturb.agent.change_report import read_change_report

    before_src = (
        "# Units: millimetres\n# --- PARAMS ---\n"
        "THICKNESS_MM = 2.0\nRELIEF_WIDTH_MM = 1.0\nLENGTH_MM = 120.0\n"
        "# --- END PARAMS ---\n"
    )
    after_src = (
        "# Units: millimetres\n# --- PARAMS ---\n"
        "THICKNESS_MM = 3.0\nRELIEF_WIDTH_MM = 1.5\nLENGTH_MM = 130.0\n"
        "# --- END PARAMS ---\n"
    )
    workspace = tmp_path / "workspace"
    gen = generate_part(
        "Build a bracket", workspace, _FakeClient(before_src),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, part_id="part0001",
    )
    write_generate_manifest(gen)
    (workspace / "aturb.toml").write_text(
        '[drift.coupled]\nTHICKNESS_MM = ["RELIEF_WIDTH_MM"]\n',
        encoding="utf-8",
    )
    result = edit_part(
        workspace, "Increase thickness to 3 mm", _FakeClient(after_src),
        StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir),
        _settings(), STUB_PACK, timeout_s=60, require_approval=False,
    )
    assert result.status == "ok" and result.promoted is True
    assert result.change_report is not None
    by_param = {a.param: a for a in result.change_report.drift_advisories}
    assert by_param["RELIEF_WIDTH_MM"].kind == "coupled_declared"
    assert by_param["RELIEF_WIDTH_MM"].driver == "THICKNESS_MM"
    assert by_param["LENGTH_MM"].kind == "drift"
    assert len(result.change_report.warnings) == 1
    assert "LENGTH_MM" in result.change_report.warnings[0]
    assert "RELIEF_WIDTH_MM" not in result.change_report.warnings[0]

    reloaded = read_change_report(workspace / "revisions" / result.revision_id)
    assert reloaded == result.change_report
    text = format_change_report(result.change_report)
    assert "Coupled parameters:" in text
    assert "RELIEF_WIDTH_MM" in text


def test_legacy_change_report_without_drift_advisories_reads_cleanly(tmp_path):
    from aturb.agent.change_report import CHANGE_REPORT_FILE, read_change_report

    (tmp_path / CHANGE_REPORT_FILE).write_text(
        'param_changes = [["LENGTH_MM", "120.0", "130.0"]]\n'
        'warnings = ["LENGTH_MM changed"]\n',
        encoding="utf-8",
    )
    report = read_change_report(tmp_path)
    assert report is not None
    assert report.drift_advisories == ()
    assert report.warnings == ("LENGTH_MM changed",)

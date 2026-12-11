"""Offline validation and real-FreeCAD native SheetMetal integration tests."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from aturb.config import active_pack, load_config
from aturb.contract.types import BuildRequest
from aturb.packs import default_packs_root, load_runner
from aturb.verify.holes import find_holes
from aturb.verify.step import load_step
from packs.freecad import sheetmetal as sm

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
THICKNESS_MM = 2.0
RADIUS_MM = 2.0
K_FACTOR = 0.40

ONE_BEND = """    base = sm.make_base_plate(doc, 60.0, 40.0, 2.0)
    edge = sm.find_edge_by_midpoint(base, (60.0, 20.0, 2.0))
    final = sm.add_flange(doc, base, edge, 25.0, name="Bend1")
"""

TWO_BENDS_WITH_HOLES = """    base = sm.make_base_plate(doc, 80.0, 40.0, 2.0)
    hole1 = doc.addObject("Part::Cylinder", "Hole1")
    hole1.Radius = 3.0
    hole1.Height = 2.0
    hole1.Placement.Base.x = 20.0
    hole1.Placement.Base.y = 20.0
    cut1 = doc.addObject("Part::Cut", "Cut1")
    cut1.Base = base
    cut1.Tool = hole1
    hole2 = doc.addObject("Part::Cylinder", "Hole2")
    hole2.Radius = 3.0
    hole2.Height = 2.0
    hole2.Placement.Base.x = 60.0
    hole2.Placement.Base.y = 20.0
    cut2 = doc.addObject("Part::Cut", "Cut2")
    cut2.Base = cut1
    cut2.Tool = hole2
    doc.recompute()
    edge1 = sm.find_edge_by_midpoint(cut2, (0.0, 20.0, 2.0))
    bend1 = sm.add_flange(doc, cut2, edge1, 25.0, name="Bend1")
    edge2 = sm.find_edge_by_midpoint(bend1, (80.0, 20.0, 2.0))
    final = sm.add_flange(doc, bend1, edge2, 25.0, name="Bend2")
"""

THREE_BENDS = """    base = sm.make_base_plate(doc, 80.0, 40.0, 2.0)
    edge1 = sm.find_edge_by_midpoint(base, (0.0, 20.0, 2.0))
    bend1 = sm.add_flange(doc, base, edge1, 25.0, name="Bend1")
    edge2 = sm.find_edge_by_midpoint(bend1, (80.0, 20.0, 2.0))
    bend2 = sm.add_flange(doc, bend1, edge2, 25.0, name="Bend2")
    edge3 = sm.find_edge_by_midpoint(bend2, (-4.0, 20.0, 25.0))
    final = sm.add_flange(doc, bend2, edge3, 10.0, name="Bend3")
"""

RUNNER_SOURCE = '''import sheetmetal as sm
# --- PARAMS ---
LENGTH_MM, WIDTH_MM, THICKNESS_MM = 60.0, 40.0, 2.0
FLANGE_MM = 25.0
BEND_RADIUS_MM = 2.0
# --- END PARAMS ---
def build(doc):
    base = sm.make_base_plate(doc, LENGTH_MM, WIDTH_MM, THICKNESS_MM)
    edge = sm.find_edge_by_midpoint(base, (LENGTH_MM, WIDTH_MM / 2, THICKNESS_MM))
    bend = sm.add_flange(doc, base, edge, FLANGE_MM, radius_mm=BEND_RADIUS_MM)
    return bend
'''


def _script(body: str, bend_count: int) -> str:
    """Wrap a native build body with unfold, DXF, and flat STEP export."""
    return (
        "import sheetmetal as sm\n\n\ndef build(doc):\n" + body +
        "    result = sm.unfold_part(doc, final, k_factor=0.40, dxf_path=\"flat.dxf\")\n"
        f"    assert result.bend_count == {bend_count}\n"
        "    assert result.method == \"SheetMetal V1\"\n"
        "    assert abs(result.thickness_mm - 2.0) < 1e-6\n"
        "    unfold = doc.getObject(\"Unfold\")\n"
        "    unfold.Shape.exportStep(\"flat.step\")\n"
        "    return final\n"
    )


def _build(tmp_path: Path, part_id: str, source: str):
    """Run one generated-style source file through the production pack runner."""
    if not LOCAL_CONFIG.is_file():
        pytest.skip("the local FreeCAD configuration is not on this machine")
    cfg = load_config(LOCAL_CONFIG)
    cmd = cfg.get("packs", {}).get("freecad", {}).get("cmd", "")
    if active_pack(cfg) != "freecad" or not cmd or not Path(cmd).is_file():
        pytest.skip("the configured FreeCAD executable is not available")
    project = tmp_path / "project"
    parts = project / "parts"
    parts.mkdir(parents=True)
    (parts / f"{part_id}.py").write_text(source,
                                         encoding="utf-8", newline="\n")
    runner = load_runner("freecad", cfg, default_packs_root())
    request = BuildRequest(
        project_root=str(project), part_id=part_id,
        language="python-freecad", outputs=("step",), timeout_s=180)
    result = runner.build(request)
    missing = ("SheetMetalCmd", "SheetMetalUnfoldCmd", "importDXF")
    if result.status != "ok" and any(name in result.error_text for name in missing):
        pytest.skip("the FreeCAD SheetMetal addon is not available")
    assert result.status == "ok", result.error_text
    return project, load_step(project / result.artifacts["step"])


def _expected_flat_length(base_mm: float, flanges_mm: tuple[float, ...]) -> float:
    allowance = sm.analytical_bend_allowance(
        90.0, RADIUS_MM, THICKNESS_MM, K_FACTOR)
    return (base_mm + sum(flanges_mm)
            - len(flanges_mm) * (RADIUS_MM + THICKNESS_MM)
            + len(flanges_mm) * allowance)


def _check_flat(project: Path, expected_mm: float, tolerance_mm: float) -> None:
    """Measure the flat STEP neutrally and check the exported DXF markers."""
    flat = load_step(project / "flat.step")
    assert flat.is_valid and flat.is_single_solid
    size = flat.bbox_size
    dimensions = sorted((size.X, size.Y, size.Z))
    assert dimensions[2] == pytest.approx(expected_mm, abs=tolerance_mm)
    assert dimensions[1] == pytest.approx(40.0, abs=1e-6)
    assert dimensions[0] == pytest.approx(THICKNESS_MM, abs=1e-6)
    dxf = project / "flat.dxf"
    assert dxf.is_file() and dxf.stat().st_size > 0
    text = dxf.read_text(encoding="utf-8", errors="replace")
    assert "SECTION" in text and "EOF" in text


def test_validate_bend_params_accepts_valid_inputs():
    sm.validate_bend_params(2.0, 2.0, 90.0, 25.0)
    sm.validate_bend_params(2, 2, -90, 25, 0.4)


@pytest.mark.parametrize("override", [
    {"thickness_mm": 0.0}, {"thickness_mm": -2.0},
    {"bend_radius_mm": 0.0}, {"bend_radius_mm": -2.0},
    {"length_mm": 0.0}, {"length_mm": -25.0},
    {"angle_deg": 0.0}, {"angle_deg": 180.0}, {"angle_deg": -180.0},
    {"k_factor": 0.0}, {"k_factor": -0.1}, {"k_factor": 1.0},
    {"k_factor": 1.1}, {"thickness_mm": True},
    {"bend_radius_mm": False}, {"angle_deg": True},
    {"length_mm": False}, {"k_factor": True},
])
def test_validate_bend_params_rejects_bad_inputs(override):
    params = dict(thickness_mm=2.0, bend_radius_mm=2.0,
                  angle_deg=90.0, length_mm=25.0, k_factor=0.4)
    params.update(override)
    with pytest.raises(ValueError):
        sm.validate_bend_params(**params)


@pytest.mark.parametrize("angle", [90.0, 45.0, 135.0])
def test_analytical_bend_allowance_exact_math(angle):
    expected = (math.pi / 180.0) * angle * (2.0 + 0.4 * 2.0)
    assert sm.analytical_bend_allowance(angle, 2.0, 2.0, 0.4) == expected


def test_sheetmetal_availability_is_false_under_cpython():
    assert sm.is_sheetmetal_available() is False


def test_pack_prompt_teaches_native_sheetmetal_helpers():
    prompt = (REPO_ROOT / "packs" / "freecad" / "prompt" / "agent.md").read_text(
        encoding="utf-8")
    for name in ("make_base_plate", "add_flange", "find_edge_by_midpoint"):
        assert f"sheetmetal.{name}" in prompt


@pytest.mark.freecad
def test_one_bend_l_bracket_unfolds_and_exports_dxf(tmp_path):
    project, bent = _build(tmp_path, "one_bend", _script(ONE_BEND, 1))
    assert bent.is_valid and bent.is_single_solid
    _check_flat(project, _expected_flat_length(60.0, (25.0,)), 0.20)


@pytest.mark.freecad
def test_two_bend_holed_u_channel_unfolds_and_exports_dxf(tmp_path):
    project, bent = _build(
        tmp_path, "two_bends", _script(TWO_BENDS_WITH_HOLES, 2))
    assert bent.is_valid and bent.is_single_solid
    assert len(find_holes(bent)) >= 2
    _check_flat(project, _expected_flat_length(80.0, (25.0, 25.0)), 0.25)


@pytest.mark.freecad
def test_three_bend_chained_lipped_channel_unfolds(tmp_path):
    project, bent = _build(tmp_path, "three_bends", _script(THREE_BENDS, 3))
    assert bent.is_valid and bent.is_single_solid
    _check_flat(project, _expected_flat_length(80.0, (25.0, 25.0, 10.0)), 0.35)


@pytest.mark.freecad
def test_pack_runner_imports_sheetmetal_without_path_hacks(tmp_path):
    _, bent = _build(tmp_path, "runner_smoke", RUNNER_SOURCE)
    assert bent.is_valid and bent.is_single_solid
    assert bent.bbox_size.Z == pytest.approx(25.0, abs=1e-6)

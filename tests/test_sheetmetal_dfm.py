"""Offline and real-FreeCAD tests for sheet-metal hole detection and DFM.

The offline tests exercise the angular-coverage merge helper and the DFM
guards with synthetic holes. The FreeCAD tests build real sheet-metal parts
and check that bends and fillets are not reported as holes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aturb.config import active_pack, load_config
from aturb.contract.types import BuildRequest
from aturb.packs import default_packs_root, load_runner
from aturb.verify.engineering import analyze_step, check_hole_clearances
from aturb.verify.holes import (
    MIN_HOLE_COVERAGE_DEG,
    Hole,
    find_holes,
    merged_angular_coverage,
)
from aturb.verify.step import load_step

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"
TOL = 0.01  # starting default

U_CHANNEL = """    base = sm.make_base_plate(doc, 80.0, 40.0, 2.0)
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

THREE_BEND_FLANGE_HOLE = """    base = sm.make_base_plate(doc, 80.0, 40.0, 2.0)
    edge1 = sm.find_edge_by_midpoint(base, (0.0, 20.0, 2.0))
    bend1 = sm.add_flange(doc, base, edge1, 25.0, name="Bend1")
    edge2 = sm.find_edge_by_midpoint(bend1, (80.0, 20.0, 2.0))
    bend2 = sm.add_flange(doc, bend1, edge2, 25.0, name="Bend2")
    edge3 = sm.find_edge_by_midpoint(bend2, (-4.0, 20.0, 25.0))
    bend3 = sm.add_flange(doc, bend2, edge3, 10.0, name="Bend3")
    base_hole = doc.addObject("Part::Cylinder", "BaseHole")
    base_hole.Radius = 3.0
    base_hole.Height = 4.0
    base_hole.Placement.Base.x = 40.0
    base_hole.Placement.Base.y = 20.0
    base_hole.Placement.Base.z = -1.0
    cut1 = doc.addObject("Part::Cut", "Cut1")
    cut1.Base = bend3
    cut1.Tool = base_hole
    flange_hole = doc.addObject("Part::Cylinder", "FlangeHole")
    flange_hole.Radius = 3.0
    flange_hole.Height = 10.0
    flange_hole.Placement = App.Placement(
        App.Vector(-5.0, 20.0, 15.0), App.Rotation(App.Vector(0, 1, 0), 90))
    cut2 = doc.addObject("Part::Cut", "Cut2")
    cut2.Base = cut1
    cut2.Tool = flange_hole
    doc.recompute()
    final = cut2
"""

FILLETED_PLATE = """import Part
import FreeCAD as App

def build(doc):
    plate = Part.makeBox(80.0, 40.0, 5.0)
    vertical = []
    for edge in plate.Edges:
        box = edge.BoundBox
        if box.XLength < 1e-9 and box.YLength < 1e-9 and box.ZLength > 1.0:
            vertical.append(edge)
    plate = plate.makeFillet(5.0, vertical)
    hole = Part.makeCylinder(4.0, 5.0, App.Vector(40.0, 20.0, 0.0))
    plate = plate.cut(hole)
    obj = doc.addObject("Part::Feature", "Plate")
    obj.Shape = plate
    doc.recompute()
    return obj
"""


def _sheetmetal_script(body: str) -> str:
    return ("import sheetmetal as sm\nimport FreeCAD as App\n\n\n"
            "def build(doc):\n" + body + "    return final\n")


def _build(tmp_path: Path, part_id: str, source: str) -> Path:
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
    return project / result.artifacts["step"]


def test_two_half_circles_merge_to_a_full_hole():
    coverage = merged_angular_coverage([(0.0, 180.0), (180.0, 360.0)])
    assert coverage == pytest.approx(360.0)
    assert coverage >= MIN_HOLE_COVERAGE_DEG


def test_a_single_bend_arc_is_not_a_hole():
    assert merged_angular_coverage([(0.0, 90.0)]) < MIN_HOLE_COVERAGE_DEG


def test_an_open_end_cap_is_not_a_hole():
    assert merged_angular_coverage([(0.0, 180.0)]) < MIN_HOLE_COVERAGE_DEG


def test_overlapping_arcs_covering_the_circle_are_a_hole():
    coverage = merged_angular_coverage([(0.0, 200.0), (160.0, 360.0)])
    assert coverage == pytest.approx(360.0)
    assert coverage >= MIN_HOLE_COVERAGE_DEG


def test_a_wrapping_interval_is_measured_across_zero():
    assert merged_angular_coverage([(350.0, 370.0)]) == pytest.approx(20.0)


def test_coplanar_z_holes_still_trigger_dfm1():
    holes = [Hole(10.0, -4.0, 0.0, 0.0, True), Hole(10.0, 4.0, 0.0, 0.0, True)]
    _, _, findings = check_hole_clearances(
        holes, (-20.0, -20.0, -5.0), (20.0, 20.0, 5.0))
    assert [f.code for f in findings] == ["DFM1"]


def test_coplanar_z_holes_still_trigger_dfm2():
    holes = [Hole(10.0, -5.5, 0.0, 0.0, True), Hole(10.0, 5.5, 0.0, 0.0, True)]
    _, _, findings = check_hole_clearances(
        holes, (-20.0, -20.0, -5.0), (20.0, 20.0, 5.0))
    assert [f.code for f in findings] == ["DFM2"]


def test_orthogonal_axis_holes_do_not_trigger_dfm():
    z_hole = Hole(10.0, 0.0, 0.0, 0.0, True)
    x_hole = Hole(10.0, 0.0, 0.0, 0.0, True,
                  axis_x=1.0, axis_y=0.0, axis_z=0.0, axis_min=-5.0, axis_max=5.0)
    _, _, findings = check_hole_clearances(
        [z_hole, x_hole], (-20.0, -20.0, -5.0), (20.0, 20.0, 5.0))
    assert findings == ()


def test_separated_parallel_flange_holes_do_not_trigger_dfm():
    lower = Hole(10.0, 0.0, 0.0, 1.0, True, axis_min=0.0, axis_max=2.0)
    upper = Hole(10.0, 0.0, 0.0, 11.0, True, axis_min=10.0, axis_max=12.0)
    _, _, findings = check_hole_clearances(
        [lower, upper], (-20.0, -20.0, -5.0), (20.0, 20.0, 15.0))
    assert findings == ()


def test_overlapping_parallel_flange_holes_still_trigger_dfm1():
    lower = Hole(10.0, 0.0, 0.0, 1.0, True, axis_min=0.0, axis_max=6.0)
    upper = Hole(10.0, 8.0, 0.0, 4.0, True, axis_min=3.0, axis_max=9.0)
    _, _, findings = check_hole_clearances(
        [lower, upper], (-20.0, -20.0, -5.0), (20.0, 20.0, 15.0))
    assert [f.code for f in findings] == ["DFM1"]


def test_non_z_hole_is_not_flagged_by_dfm3():
    hole = Hole(10.0, 19.0, 0.0, 0.0, True,
                axis_x=1.0, axis_y=0.0, axis_z=0.0, axis_min=-5.0, axis_max=5.0)
    _, margin, findings = check_hole_clearances(
        [hole], (-20.0, -20.0, -5.0), (20.0, 20.0, 5.0))
    assert margin is None
    assert findings == ()


def test_z_hole_near_the_edge_still_triggers_dfm3():
    hole = Hole(10.0, 19.0, 0.0, 0.0, True)
    _, margin, findings = check_hole_clearances(
        [hole], (-20.0, -20.0, -5.0), (20.0, 20.0, 5.0))
    assert margin == pytest.approx(-4.0)
    assert [f.code for f in findings] == ["DFM3"]


@pytest.mark.freecad
def test_u_channel_holes_are_detected_and_bends_are_not(tmp_path):
    step = _build(tmp_path, "u_channel", _sheetmetal_script(U_CHANNEL))
    holes = find_holes(load_step(step))
    assert len(holes) == 2
    assert all(abs(hole.diameter - 6.0) <= TOL for hole in holes)
    report = analyze_step(step)
    assert report.hole_count == 2
    assert [f for f in report.dfm_findings
            if f.code in ("DFM1", "DFM2", "DFM3")] == []


@pytest.mark.freecad
def test_three_bend_channel_with_flange_hole(tmp_path):
    step = _build(tmp_path, "three_bend",
                  _sheetmetal_script(THREE_BEND_FLANGE_HOLE))
    holes = find_holes(load_step(step))
    assert len(holes) == 2
    assert sorted(hole.diameter for hole in holes) == pytest.approx(
        [6.0, 6.0], abs=TOL)
    report = analyze_step(step)
    assert [f for f in report.dfm_findings if f.code in ("DFM1", "DFM2")] == []


@pytest.mark.freecad
def test_filleted_plate_with_through_hole(tmp_path):
    step = _build(tmp_path, "filleted_plate", FILLETED_PLATE)
    holes = find_holes(load_step(step))
    assert len(holes) == 1
    assert abs(holes[0].diameter - 8.0) <= TOL

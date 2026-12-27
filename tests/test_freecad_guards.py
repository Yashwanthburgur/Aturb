"""Offline unit tests for FreeCAD pack modeling guards (PATCH-2 / P24-22)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from packs.freecad.harness.fc_state import (
    modeling_advisories,
    unconsumed_solid_names,
)
from packs.freecad.precheck import modeling_warnings, precheck

REPO_ROOT = Path(__file__).resolve().parents[1]
PROMPT_PATH = REPO_ROOT / "packs" / "freecad" / "prompt" / "agent.md"


@dataclass
class _FakeShape:
    Solids: list[object] = field(default_factory=list)


@dataclass
class _FakeObj:
    Name: str
    TypeId: str = "Part::Feature"
    Shape: _FakeShape | None = None
    OutList: list[object] = field(default_factory=list)
    Group: list[object] = field(default_factory=list)


def _solid_obj(name: str, type_id: str = "Part::Feature", **kwargs) -> _FakeObj:
    return _FakeObj(
        Name=name, TypeId=type_id, Shape=_FakeShape(Solids=[object()]), **kwargs,
    )


def test_clean_partdesign_body_returning_body_or_tip_has_no_unconsumed_solids():
    sketch = _FakeObj(Name="Sketch", TypeId="Sketcher::SketchObject")
    pad = _solid_obj("Pad", "PartDesign::Pad", OutList=[sketch])
    pocket = _solid_obj("Pocket", "PartDesign::Pocket", OutList=[pad])
    body = _solid_obj(
        "Body", "PartDesign::Body",
        OutList=[sketch, pad, pocket],
        Group=[sketch, pad, pocket],
    )
    objects = [body, sketch, pad, pocket]

    assert unconsumed_solid_names(objects, body) == []
    assert unconsumed_solid_names(objects, pocket) == []
    assert modeling_advisories(objects, body) == []
    assert modeling_advisories(objects, pocket) == []


def test_clean_sheetmetal_chain_has_no_unconsumed_solids():
    base = _solid_obj("BasePlate", "Part::Feature")
    tool = _solid_obj("HoleTool", "Part::Cylinder")
    cut = _solid_obj("Cut", "Part::Cut", OutList=[base, tool])
    bend = _solid_obj("Bend", "Part::FeaturePython", OutList=[cut])
    objects = [base, tool, cut, bend]

    assert unconsumed_solid_names(objects, bend) == []
    assert modeling_advisories(objects, bend) == []


def test_unconsumed_loose_solid_and_unreturned_downstream_cut_are_flagged():
    body = _solid_obj("Body", "PartDesign::Body")
    loose = _solid_obj("ExtraFlange", "Part::Box")
    assert unconsumed_solid_names([body, loose], body) == ["ExtraFlange"]
    advisories = modeling_advisories([body, loose], body)
    assert any("ExtraFlange" in line for line in advisories)

    base = _solid_obj("Base", "Part::Box")
    tool = _solid_obj("Tool", "Part::Cylinder")
    cut = _solid_obj("Cut", "Part::Cut", OutList=[base, tool])
    assert unconsumed_solid_names([base, tool, cut], base) == ["Cut"]
    base_adv = modeling_advisories([base, tool, cut], base)
    assert any("Cut" in line for line in base_adv)
    assert any("Part::Box" in line for line in base_adv)


def test_modeling_warnings_flags_raw_primitives_without_body_and_allows_sheetmetal():
    raw_src = (
        "def build(doc):\n"
        '    box = doc.addObject("Part::Box", "Box")\n'
        "    return box\n"
    )
    assert precheck(raw_src) == ("ok", [])
    warnings = modeling_warnings(raw_src)
    assert len(warnings) == 1
    assert "Part::Box" in warnings[0]

    body_src = (
        "def build(doc):\n"
        '    body = doc.addObject("PartDesign::Body", "Body")\n'
        "    return body\n"
    )
    assert modeling_warnings(body_src) == []

    sm_src = (
        "import sheetmetal\n"
        "def build(doc):\n"
        '    cyl = doc.addObject("Part::Cylinder", "Hole")\n'
        "    return cyl\n"
    )
    assert modeling_warnings(sm_src) == []


def test_freecad_prompt_documents_partdesign_body_discipline():
    text = PROMPT_PATH.read_text(encoding="utf-8")
    assert 'doc.addObject("PartDesign::Body", "Body")' in text
    assert 'body.newObject("PartDesign::Body", "Body")' not in text
    assert "## Solid-modeling discipline" in text

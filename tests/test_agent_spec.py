"""Drawing spec validation, persistence, rendering, and confirmation tests."""

from __future__ import annotations

from dataclasses import replace

import pytest

from aturb.agent.spec import (
    DrawingSpec,
    SpecChain,
    SpecDimension,
    SpecNotes,
    SpecUnknown,
    confirm_spec,
    load_spec,
    render_spec_markdown,
    save_spec,
    spec_to_requirement,
)


def _spec(*, projection="third", unknowns=()) -> DrawingSpec:
    dimensions = (
        SpecDimension("overall_length", "overall length",
                      70, "mm", "+/-0.1", "front", "high"),
        SpecDimension("left_edge", "left edge", 15, "mm"),
        SpecDimension("span", "span", 40, "mm"),
        SpecDimension("right_edge", "right edge", 15, "mm"),
    )
    notes = SpecNotes(material="MS", thickness_mm=2, units="mm",
                      projection_angle=projection, scale="1:1", hole_count=2,
                      hole_diameters_mm=(5, 10), general_notes=("Deburr edges",))
    return DrawingSpec("pending", "sheet.png", "Mounting plate", notes, dimensions,
                       (SpecChain("overall_length", ("left_edge", "span", "right_edge"),
                                  "additive width"),), tuple(unknowns), "v1")


def test_dataclass_validation():
    with pytest.raises(ValueError, match="confidence"):
        SpecDimension("d", "feature", 1, "mm", confidence="certain")
    for value in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            SpecDimension("d", "feature", value, "mm")
    with pytest.raises(ValueError, match="unit"):
        SpecDimension("d", "feature", 1, " ")
    with pytest.raises(ValueError, match="projection_angle"):
        SpecNotes(projection_angle="second")


def test_atomic_toml_round_trip_preserves_every_record(tmp_path):
    original = _spec(unknowns=(SpecUnknown(
        "u1", "material", "What material?"),))
    toml_path, md_path = save_spec(original, tmp_path)
    assert load_spec(tmp_path) == original
    assert load_spec(toml_path) == original
    assert md_path.is_file()
    assert not list(tmp_path.glob("*.tmp"))
    text = toml_path.read_text(encoding="utf-8")
    assert "[[dimensions]]" in text and "[[chains]]" in text and "[[unknowns]]" in text


def test_markdown_has_status_tables_chains_and_unknowns():
    markdown = render_spec_markdown(_spec(
        projection="unknown", unknowns=(SpecUnknown("u1", "material", "What material?"),)))
    assert "PENDING CONFIRMATION" in markdown
    assert "| id | feature | value | unit | tolerance | view | confidence |" in markdown
    assert "overall_length" in markdown and "additive width" in markdown
    assert "OPEN" in markdown and "What material?" in markdown


def test_confirmation_blocks_unknown_projection_and_open_unknowns():
    with pytest.raises(ValueError, match="projection_angle"):
        confirm_spec(_spec(projection="unknown"))
    spec = _spec(unknowns=(SpecUnknown("u1", "material", "What material?"),))
    with pytest.raises(ValueError, match="unresolved unknowns"):
        confirm_spec(spec)
    confirmed = confirm_spec(spec, answers={"u1": "Mild steel"})
    assert confirmed.status == "confirmed"
    assert confirmed.unknowns[0].resolved_answer == "Mild steel"


def test_projection_override_auto_resolves_matching_unknown():
    spec = _spec(projection="unknown", unknowns=(
        SpecUnknown("u_projection", "projection_angle", "Which projection?"),))
    confirmed = confirm_spec(spec, overrides={"projection_angle": "first"})
    assert confirmed.status == "confirmed"
    assert confirmed.notes.projection_angle == "first"
    assert confirmed.unresolved_unknowns == ()
    assert confirmed.unknowns[0].resolved_answer == "set to first"


def test_dimension_override_auto_resolves_both_field_spellings():
    spec = _spec(unknowns=(
        SpecUnknown("u1", "dim:overall_length", "Which length?"),
        SpecUnknown("u2", "overall_length", "Confirm the length"),))
    confirmed = confirm_spec(spec, overrides={"dim:overall_length": "72.5"})
    assert confirmed.dimensions[0].value == 72.5
    assert confirmed.unresolved_unknowns == ()
    assert all(item.resolved_answer ==
               "set to 72.5" for item in confirmed.unknowns)


def test_allow_unresolved_is_explicit():
    confirmed = confirm_spec(
        _spec(projection="unknown"), allow_unresolved=True)
    assert confirmed.status == "confirmed"
    assert confirmed.notes.projection_angle == "unknown"


def test_requirement_is_confirmed_and_declarative():
    with pytest.raises(ValueError, match="unconfirmed"):
        spec_to_requirement(_spec())
    spec = _spec(unknowns=(SpecUnknown("u1", "material", "Material?", "MS"),))
    requirement = spec_to_requirement(replace(spec, status="confirmed"))
    assert "Confirmed engineering requirement" in requirement
    assert "Material: MS" in requirement
    assert "70 mm tolerance +/-0.1" in requirement
    assert "Clarification material: MS" in requirement
    assert "create_" not in requirement and "API" not in requirement

"""Tests for the face counts by surface type.

The committed fixture is a 120 x 60 x 5 plate with two 10 mm through-holes, so
it holds six planar faces and two cylindrical faces.

The fillet case is built in memory with build123d calls that are recorded in
docs/api_notes/build123d.md.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from build123d import Box, fillet

from aturb.verify.faces import face_type_counts
from aturb.verify.step import load_step

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = REPO_ROOT / "packs" / "stub" / "fixtures" / "plate_2holes.step"

FILLET_RADIUS = 2.0  # starting default


def test_the_model_and_its_shape_give_the_same_counts():
    """A StepModel and the shape it holds give the same counts."""
    model = load_step(FIXTURE_PATH)

    assert face_type_counts(model) == face_type_counts(model.shape)


def test_the_fixture_holds_six_planar_faces():
    """The plate fixture holds six planar faces."""
    counts = face_type_counts(load_step(FIXTURE_PATH))

    assert counts["plane"] == 6


def test_the_fixture_holds_two_cylindrical_faces():
    """The plate fixture holds two cylindrical faces, one per hole wall."""
    counts = face_type_counts(load_step(FIXTURE_PATH))

    assert counts["cylinder"] == 2


def test_every_face_is_counted_once():
    """The counts add up to the number of faces of the model."""
    model = load_step(FIXTURE_PATH)

    counts = face_type_counts(model)

    assert sum(counts.values()) == len(model.faces)


def test_the_keys_are_sorted():
    """The keys of the counts are sorted, so the result is deterministic."""
    counts = face_type_counts(load_step(FIXTURE_PATH))

    assert list(counts) == sorted(counts)


def test_a_plain_box_holds_only_planar_faces():
    """A box without fillets holds six planar faces and nothing else."""
    counts = face_type_counts(Box(10, 10, 10))

    assert counts == {"plane": 6}


def test_a_filleted_box_gains_cylindrical_and_spherical_faces():
    """Fillet every edge of a box and the surface types change.

    Each of the twelve edges gains a cylindrical face and each of the eight
    corners gains a spherical one, so a dropped fillet changes the counts even
    when the volume barely moves.
    """
    filleted = fillet(Box(10, 10, 10).edges(), radius=FILLET_RADIUS)

    counts = face_type_counts(filleted)

    assert counts["plane"] == 6
    assert counts["cylinder"] == 12
    assert counts["sphere"] == 8


@pytest.mark.parametrize("value", [None, "not a shape", Path("part.step")])
def test_an_unsupported_input_raises_type_error(value):
    """Anything that is not a model or a shape is refused."""
    with pytest.raises(TypeError):
        face_type_counts(value)

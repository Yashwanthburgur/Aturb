"""Count the faces of a neutral model by surface type.

A dropped fillet or chamfer barely changes the volume of a part, so a volume
check cannot see it. The surface type of every face can: a rounded edge adds a
cylindrical face and a rounded corner adds a spherical one, so the counts by
surface type change when such a feature is lost.

The counts are read from geometry that was already loaded, so this module never
reads a STEP file itself. Every build123d call it uses is recorded in
docs/api_notes/build123d.md.
"""

from __future__ import annotations

from build123d import Shape

from aturb.verify.step import StepModel


def face_type_counts(shape: StepModel | Shape) -> dict[str, int]:
    """Return the number of faces of the model for each surface type.

    The keys are the lowercase names of the surface types, such as ``plane``,
    ``cylinder`` and ``sphere``. They are sorted, so the same geometry always
    gives the same result. Every face is counted exactly once.

    A ``StepModel`` is read through its ``faces`` property and a raw shape
    through its ``faces`` method, so a model and the shape it holds give the
    same counts.
    """
    if isinstance(shape, StepModel):
        faces = shape.faces
    elif isinstance(shape, Shape):
        faces = shape.faces()
    else:
        raise TypeError(
            "face_type_counts() needs a StepModel or a build123d Shape, "
            f"not {type(shape).__name__}")
    counts: dict[str, int] = {}
    for face in faces:
        name = face.geom_type.name.lower()
        counts[name] = counts.get(name, 0) + 1
    return {name: counts[name] for name in sorted(counts)}

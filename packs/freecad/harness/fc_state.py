"""Pure helpers for reading FreeCAD feature states and modeling hygiene.

Kept in its own module so the rules can be unit tested without FreeCAD.
The failure rule is recorded in docs/api_notes/freecad.md (T1.23): a failed
feature shows the "Invalid" flag, a working feature shows "Up-to-date", and a
container that merely holds a failed feature shows "Touched" only.
"""

from __future__ import annotations

INVALID_FLAG = "Invalid"
RAW_PART_PRIMITIVE_TYPES = frozenset({
    "Part::Box",
    "Part::Cylinder",
    "Part::Sphere",
    "Part::Cone",
    "Part::Torus",
})


def failed_feature_names(objects) -> list[str]:
    """Return the names of the objects whose State carries the Invalid flag."""
    return [
        obj.Name for obj in objects
        if INVALID_FLAG in getattr(obj, "State", [])
    ]


def _has_solids(obj) -> bool:
    """True when ``obj`` carries a shape with at least one solid."""
    try:
        shape = getattr(obj, "Shape", None)
        solids = getattr(shape, "Solids", None)
        return bool(solids) and len(solids) > 0
    except Exception:
        return False


def _group_contains(container, target, target_name: str | None, seen: set[int]) -> bool:
    """True when ``container`` owns ``target`` directly or transitively via Group."""
    if id(container) in seen:
        return False
    seen.add(id(container))
    for child in getattr(container, "Group", ()) or ():
        if child is target or (target_name and getattr(child, "Name", None) == target_name):
            return True
        if _group_contains(child, target, target_name, seen):
            return True
    return False


def unconsumed_solid_names(objects, returned_obj) -> list[str]:
    """Return top-level solid object names not consumed by the returned object.

    Objects owned by a ``Group`` or referenced by another object's ``OutList``
    are considered consumed. A container (such as ``PartDesign::Body``) whose
    ``Group`` owns ``returned_obj`` is treated as the owner of the returned
    feature rather than an unconsumed solid.
    """
    items = list(objects or ())
    returned_name = getattr(returned_obj, "Name", None)

    consumed: set[str] = set()
    for obj in items:
        for attr in ("OutList", "Group"):
            for child in getattr(obj, attr, ()) or ():
                child_name = getattr(child, "Name", None)
                if child_name:
                    consumed.add(child_name)

    owners: set[str] = set()
    for obj in items:
        obj_name = getattr(obj, "Name", None)
        if obj_name and _group_contains(obj, returned_obj, returned_name, set()):
            owners.add(obj_name)

    unconsumed: list[str] = []
    for obj in items:
        name = getattr(obj, "Name", "")
        if not name:
            continue
        if obj is returned_obj or (returned_name and name == returned_name):
            continue
        if name in consumed or name in owners:
            continue
        if _has_solids(obj):
            unconsumed.append(name)
    return unconsumed


def modeling_advisories(objects, returned_obj) -> list[str]:
    """Return non-blocking advisory lines for document hygiene issues."""
    advisories: list[str] = []
    unconsumed = unconsumed_solid_names(objects, returned_obj)
    if unconsumed:
        joined = ", ".join(unconsumed)
        advisories.append(
            f"unconsumed solid object(s) left in document: {joined}"
        )
    returned_type = getattr(returned_obj, "TypeId", "")
    if returned_type in RAW_PART_PRIMITIVE_TYPES:
        advisories.append(
            f"returned object uses raw primitive {returned_type} "
            "instead of a PartDesign::Body"
        )
    return advisories

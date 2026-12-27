"""Static safety check for part files, run before the CAD is ever launched."""

from __future__ import annotations

import ast

ALLOWED_IMPORTS = {"FreeCAD", "Part",
                   "PartDesign", "Sketcher", "math", "sheetmetal"}
BANNED_CALLS = {
    "open", "exec", "eval", "compile", "__import__", "input", "globals",
    "locals", "vars", "getattr", "setattr", "delattr", "breakpoint",
}
BANNED_NAMES = {"__builtins__"}
RAW_PART_PRIMITIVES = frozenset({
    "Part::Box",
    "Part::Cylinder",
    "Part::Sphere",
    "Part::Cone",
    "Part::Torus",
})


def _call_target(func: ast.AST) -> tuple[str | None, str | None]:
    """Return the ``(root name, called attribute)`` of one call target.

    Chained attribute and subscript nodes are walked down to the root, so
    ``obj.eval`` and ``__builtins__["exec"]`` both expose the name at the base
    of the chain and the attribute that is actually called.
    """
    node = func
    leaf = node.attr if isinstance(node, ast.Attribute) else None
    while True:
        if isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        elif isinstance(node, ast.Name):
            return node.id, leaf
        else:
            return None, leaf


def precheck(source: str) -> tuple[str, list[str]]:
    """Return ("ok", []) or ("syntax_error", [msg]) or ("rejected_unsafe", [reasons])."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return ("syntax_error", [str(exc)])

    reasons: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_IMPORTS:
                    reasons.append(
                        f"line {node.lineno}: import of {alias.name!r} is not allowed")
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split(".")[0] not in ALLOWED_IMPORTS:
                reasons.append(
                    f"line {node.lineno}: import from {node.module!r} is not allowed")
        elif isinstance(node, ast.Name):
            if node.id in BANNED_NAMES:
                reasons.append(
                    f"line {node.lineno}: reference to {node.id} is not allowed")
        elif isinstance(node, ast.Call):
            root, leaf = _call_target(node.func)
            if leaf in BANNED_CALLS:
                reasons.append(
                    f"line {node.lineno}: call to {leaf}() is banned")
            elif root in BANNED_CALLS or root in BANNED_NAMES:
                reasons.append(
                    f"line {node.lineno}: call to {root}() is banned")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                reasons.append(
                    f"line {node.lineno}: dunder attribute {node.attr!r} is banned")

    if reasons:
        return ("rejected_unsafe", reasons)
    return ("ok", [])


def modeling_warnings(source: str) -> list[str]:
    """Return non-blocking modeling hygiene advisories for a part script.

    Flags non-sheet-metal scripts that instantiate raw ``Part::*`` primitives
    without creating a ``PartDesign::Body``. Never rejects or raises on syntax
    errors (those are handled by ``precheck``).
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    uses_sheetmetal = False
    uses_body = False
    raw_primitives: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name.split(".")[0] == "sheetmetal" for a in node.names):
                uses_sheetmetal = True
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split(".")[0] == "sheetmetal":
                uses_sheetmetal = True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value == "PartDesign::Body":
                uses_body = True
            elif node.value in RAW_PART_PRIMITIVES:
                if node.value not in raw_primitives:
                    raw_primitives.append(node.value)

    if uses_sheetmetal or uses_body or not raw_primitives:
        return []
    joined = ", ".join(raw_primitives)
    return [
        f"script uses raw primitive(s) ({joined}) without PartDesign::Body"
    ]

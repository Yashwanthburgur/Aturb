"""The FreeCAD panel imports nothing from aturb/ or clients/viewer/."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PANEL_DIR = REPO_ROOT / "clients" / "freecad_panel"
ALLOWED_TOP = sys.stdlib_module_names | {
    "FreeCAD", "FreeCADGui", "PySide", "PySide2", "PySide6", "clients",
}


def _imports(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                yield f".{node.module or ''}"
            else:
                yield node.module or ""


def test_no_forbidden_imports():
    for py_file in sorted(PANEL_DIR.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for module in _imports(tree):
            top = module.split(".")[0]
            assert top != "aturb", f"{py_file}: forbidden import {module}"
            if top == "clients":
                assert module == "clients.freecad_panel" or module.startswith(
                    "clients.freecad_panel."), f"{py_file}: forbidden import {module}"
            else:
                assert top in ALLOWED_TOP, f"{py_file}: forbidden import {module}"

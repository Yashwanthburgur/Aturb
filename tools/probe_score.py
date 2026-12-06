"""Score a generate workspace against a truth.toml.

Usage:
    uv run python tools/probe_score.py <workspace> <truth.toml>

Reads ``<workspace>/result.toml`` as written by ``write_generate_manifest``
and compares the geometry fields against the checks present in
``truth.toml``. Checks not specified in ``truth.toml`` are skipped. Prints
one ``PASS`` / ``FAIL`` line per check, then ``passed N of M``.

``truth.toml`` keys (all optional; absent keys are skipped):

    is_valid = true
    is_single_solid = true
    bbox_size = [120.0, 60.0, 5.0]
    bbox_order = "ordered"   # or "sorted"; default "ordered"
    hole_count = 2
    hole_diameters = [10.0, 10.0]

When ``result.toml`` carries no geometry fields (a failed build, i.e.
``result.geometry is None``), every specified check is scored as
``FAIL (missing geometry)`` and the tool still prints ``passed 0 of M``.

Exit codes: 0 when every specified check passes (and at least one check is
specified), 1 when any check fails, 2 on bad CLI args or missing files.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

TOLERANCE_MM = 0.05  # starting default
BBOX_ORDER_DEFAULT = "ordered"  # starting default
GEOMETRY_KEYS = (
    "is_valid",
    "is_single_solid",
    "volume",
    "bbox_size",
    "hole_count",
    "holes",
)


def _load_toml(path: Path) -> dict | None:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None


def _close(actual: float, expected: float) -> bool:
    # The epsilon absorbs binary floating-point rounding at the boundary.
    return abs(actual - expected) <= TOLERANCE_MM + 1e-9


def _check_bool(result: dict, key: str, expected: object) -> tuple[bool, str]:
    actual = result.get(key)
    ok = isinstance(actual, bool) and isinstance(
        expected, bool) and actual == expected
    return ok, f"expected {expected}, got {actual}"


def _check_bbox(result: dict, truth: dict) -> tuple[bool, str]:
    expected = truth["bbox_size"]
    order = truth.get("bbox_order", BBOX_ORDER_DEFAULT)
    actual = result.get("bbox_size")
    if not isinstance(actual, list) or len(actual) != len(expected):
        return False, f"expected {expected}, got {actual}"
    exp = [float(v) for v in expected]
    act = [float(v) for v in actual]
    if order == "sorted":
        exp, act = sorted(exp), sorted(act)
    ok = all(_close(a, e) for a, e in zip(act, exp, strict=True))
    return ok, f"expected {expected} ({order}), got {actual}"


def _check_hole_count(result: dict, expected: object) -> tuple[bool, str]:
    actual = result.get("hole_count")
    ok = (
        isinstance(actual, int)
        and not isinstance(actual, bool)
        and isinstance(expected, int)
        and not isinstance(expected, bool)
        and actual == expected
    )
    return ok, f"expected {expected}, got {actual}"


def _check_hole_diameters(result: dict, expected: object) -> tuple[bool, str]:
    holes = result.get("holes")
    if not isinstance(expected, list):
        return False, f"hole_diameters must be a list, got {expected!r}"
    if not isinstance(holes, list):
        return False, f"expected diameters {expected}, got no holes list"
    try:
        actual = sorted(float(hole["diameter"]) for hole in holes)
    except (KeyError, TypeError, ValueError):
        return False, "malformed holes in result.toml"
    exp = sorted(float(d) for d in expected)
    if len(actual) != len(exp):
        return False, f"expected {exp}, got {actual}"
    ok = all(_close(a, e) for a, e in zip(actual, exp, strict=True))
    return ok, f"expected {exp}, got {actual}"


def _run_check(name: str, result: dict, truth: dict) -> tuple[bool, str]:
    if name == "is_valid":
        return _check_bool(result, "is_valid", truth["is_valid"])
    if name == "is_single_solid":
        return _check_bool(result, "is_single_solid", truth["is_single_solid"])
    if name == "bbox_size":
        return _check_bbox(result, truth)
    if name == "hole_count":
        return _check_hole_count(result, truth["hole_count"])
    if name == "hole_diameters":
        return _check_hole_diameters(result, truth["hole_diameters"])
    raise AssertionError(f"unknown check: {name}")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: probe_score.py <workspace> <truth.toml>", file=sys.stderr)
        return 2
    workspace = Path(args[0])
    truth_path = Path(args[1])
    result_path = workspace / "result.toml"
    if not workspace.is_dir():
        print(f"error: workspace not found: {workspace}", file=sys.stderr)
        return 2
    if not result_path.is_file():
        print(f"error: result.toml not found in {workspace}", file=sys.stderr)
        return 2
    if not truth_path.is_file():
        print(f"error: truth file not found: {truth_path}", file=sys.stderr)
        return 2
    truth = _load_toml(truth_path)
    if truth is None:
        return 2
    result = _load_toml(result_path)
    if result is None:
        return 2
    bbox_order = truth.get("bbox_order", BBOX_ORDER_DEFAULT)
    if bbox_order not in ("ordered", "sorted"):
        print(
            f"error: bbox_order must be 'ordered' or 'sorted', got {bbox_order!r}",
            file=sys.stderr,
        )
        return 2

    specified = [
        name
        for name in ("is_valid", "is_single_solid", "bbox_size", "hole_count",
                     "hole_diameters")
        if name in truth
    ]
    if not specified:
        print("error: truth.toml specifies no known checks", file=sys.stderr)
        return 2

    has_geometry = any(key in result for key in GEOMETRY_KEYS)
    passed = 0
    for name in specified:
        if not has_geometry:
            print(f"FAIL {name} (missing geometry)")
            continue
        ok, detail = _run_check(name, result, truth)
        if ok:
            print(f"PASS {name}")
            passed += 1
        else:
            print(f"FAIL {name} ({detail})")
    total = len(specified)
    print(f"passed {passed} of {total}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())

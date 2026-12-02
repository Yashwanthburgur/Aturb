"""Grade one edited part against the expected values of its edit task.

The measuring library is imported inside the helpers, so importing this module
never starts a CAD.
"""

from __future__ import annotations

import math
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aturb.agent import revisions
from aturb.agent.change_report import PARAM_FLOAT_TOL
from aturb.agent.params import extract_params
from aturb.evals.edit_task import EditTask, EditTaskError
from aturb.workspace.paths import PathEscapeError, resolve_inside

if TYPE_CHECKING:
    from aturb.verify.result import CheckResult

VOLUME_REL_TOL = 1e-4  # starting default
BBOX_ABS_TOL_MM = 0.01  # starting default
HOLE_DIA_TOL_MM = 0.01  # starting default
ZERO_VOLUME_TOL = 1e-9  # starting default
MAX_SCORE = 1.0  # starting default

EXPECTED_EDIT_FILE_NAME = "expected_edit.toml"
REQUIRED_KEYS = ("part_id", "volume_mm3", "bbox_size_mm", "hole_count",
                 "hole_diameters_mm", "face_types", "changed_params",
                 "unchanged_params")
CHECK_NAMES = ("volume", "bbox_x", "bbox_y", "bbox_z", "hole_count",
               "hole_diameters", "face_types", "changed_params",
               "unchanged_params")


def _is_number(value: object) -> bool:
    """True when the value is a number and not a boolean."""
    return not isinstance(value, bool) and isinstance(value, (int, float))


_TYPES = {
    "part_id": lambda v: isinstance(v, str) and bool(v.strip()),
    "volume_mm3": _is_number,
    "bbox_size_mm": lambda v: isinstance(v, list) and all(
        _is_number(item) for item in v),
    "hole_count": lambda v: type(v) is int,
    "hole_diameters_mm": lambda v: isinstance(v, list) and all(
        _is_number(item) for item in v),
    "face_types": lambda v: isinstance(v, dict) and all(
        type(item) is int for item in v.values()),
    "changed_params": lambda v: isinstance(v, dict) and all(
        isinstance(item, str) or _is_number(item) for item in v.values()),
    "unchanged_params": lambda v: isinstance(v, list) and all(
        isinstance(item, str) and bool(item.strip()) for item in v),
}


@dataclass(frozen=True)
class EditGrade:
    """The outcome of grading one edited part against its expectations."""

    checks: tuple[CheckResult, ...]
    score: float
    max_score: float
    passed: bool
    drifted_params: tuple[str, ...] = ()


def load_expected_edit(path: Path) -> dict[str, Any]:
    """Read the expectation file of one edit task and check it."""
    path = Path(path)
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise EditTaskError(
            f"the expectation file {path} does not exist") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise EditTaskError(
            f"the expectation file {path} cannot be read: {exc}") from exc
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    if missing:
        raise EditTaskError(f"the expectation file {path} is missing key(s): "
                            f"{', '.join(missing)}")
    for key, value in raw.items():
        kind = _TYPES.get(key)
        if kind is None or not kind(value):
            raise EditTaskError(
                f"the expectation file {path} key {key!r} holds a bad value")
    if len(raw["bbox_size_mm"]) != 3:
        raise EditTaskError(f"the expectation file {path} key 'bbox_size_mm' "
                            f"must hold three numbers")
    return raw


def grade_edit(
    task: EditTask,
    workspace: Path,
    *,
    expected_path: Path | None = None,
    seed_source: str | None = None,
) -> EditGrade:
    """Grade the active revision of a workspace against the expectations.

    A missing expectation file raises ``EditTaskError``.
    """
    from aturb.evals.answer import AnswerSpec
    from aturb.evals.edit_expect import measure_expected
    from aturb.evals.scoring import score_task

    expected = load_expected_edit(Path(expected_path) if expected_path is not None
                                  else task.task_dir / EXPECTED_EDIT_FILE_NAME)
    try:
        source, step_path = _active(Path(workspace))
    except (OSError, ValueError, PathEscapeError) as exc:
        return _failed_grade(f"the workspace cannot be graded: {exc}")
    try:
        measured = measure_expected(step_path)
    except Exception as exc:
        return _failed_grade(f"the STEP file cannot be measured: {exc}")
    if seed_source is None:
        try:
            seed_source = task.seed_part.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            seed_source = ""
    params = {entry.name: entry.value for entry in extract_params(source)}
    seed = {entry.name: entry.value for entry in extract_params(seed_source)}
    checks = _geometry_checks(expected, measured)
    changed, _drift = _params_check(
        "changed_params", expected["changed_params"], params)
    unchanged, drifted = _params_check(
        "unchanged_params",
        {name: seed.get(name) for name in expected["unchanged_params"]},
        params, drift=True)
    checks += [changed, unchanged]
    answer = AnswerSpec(task_id=task.task_id, part_id=task.part_id,
                        expect_file=EXPECTED_EDIT_FILE_NAME,
                        required_checks=CHECK_NAMES, max_score=MAX_SCORE)
    score, _error = score_task(answer, checks)
    return EditGrade(
        checks=tuple(checks), score=score, max_score=MAX_SCORE,
        passed=all(check.passed for check in checks), drifted_params=drifted)


def _active(workspace: Path) -> tuple[str, Path]:
    """Return the source and the STEP file of the active revision."""
    revision_dir = revisions.active_revision_dir(Path(workspace))
    manifest = revisions.read_manifest(
        revision_dir / revisions.MANIFEST_FILE_NAME)
    if not revisions.is_verified_manifest(manifest, revision_dir):
        raise ValueError("the active revision holds no verified part")
    step_file = manifest.get("step_file")
    if not isinstance(step_file, str) or not step_file.strip():
        raise ValueError("the active revision names no STEP file")
    try:
        step_path = resolve_inside(revision_dir, step_file)
    except (OSError, ValueError, PathEscapeError) as exc:
        raise ValueError("the STEP file is not inside the revision") from exc
    if not step_path.is_file():
        raise ValueError(
            f"the STEP file of the active revision is missing: {step_path}")
    return revisions.read_part_source(revision_dir, manifest), step_path


def _result(name: str, passed: bool, expected: float | None = None,
            actual: float | None = None, tolerance: float = 0.0,
            message: str = "") -> CheckResult:
    """Build one check result, loading the measuring library only when used."""
    from aturb.verify.result import CheckResult
    return CheckResult(name=name, passed=passed, expected=expected,
                       actual=actual, tolerance=tolerance, message=message)


def _failed_grade(message: str) -> EditGrade:
    """Return a grade that failed every check, with the reason in the message."""
    checks = tuple(_result(name, False, message=message)
                   for name in CHECK_NAMES)
    return EditGrade(checks=checks, score=0.0, max_score=MAX_SCORE, passed=False)


def _diff(passed: bool, label: str, expected: object, actual: object,
          unit: str = "") -> str:
    """Return the text of a failed comparison, or an empty text when it passed."""
    return "" if passed else f"{label}: expected {expected}{unit}, got {actual}{unit}"


def _geometry_checks(expected: dict, measured: dict) -> list[CheckResult]:
    """Return the checks that compare the measured geometry with the expected."""
    checks: list[CheckResult] = []
    want = float(expected["volume_mm3"])
    got = float(measured["volume_mm3"])
    if want == 0.0:
        passed, tolerance = abs(got) <= ZERO_VOLUME_TOL, ZERO_VOLUME_TOL
    else:
        passed, tolerance = abs(got - want) / \
            abs(want) <= VOLUME_REL_TOL, VOLUME_REL_TOL
    checks.append(_result("volume", passed, want, got, tolerance,
                          _diff(passed, "the volume differs", want, got, " mm^3")))
    for index, name in enumerate(("bbox_x", "bbox_y", "bbox_z")):
        want = float(expected["bbox_size_mm"][index])
        got = float(measured["bbox_size_mm"][index])
        passed = abs(got - want) <= BBOX_ABS_TOL_MM
        checks.append(_result(name, passed, want, got, BBOX_ABS_TOL_MM,
                              _diff(passed, f"the {name} size differs", want, got, " mm")))
    want = float(expected["hole_count"])
    got = float(measured["hole_count"])
    checks.append(_result("hole_count", got == want, want, got, 0.0,
                          _diff(got == want, "the hole count differs", want, got)))
    want = [float(value) for value in expected["hole_diameters_mm"]]
    got = [float(value) for value in measured["hole_diameters_mm"]]
    passed = len(want) == len(got) and all(
        abs(actual - expected) <= HOLE_DIA_TOL_MM
        for expected, actual in zip(want, got, strict=False))
    checks.append(_result("hole_diameters", passed, tolerance=HOLE_DIA_TOL_MM,
                          message=_diff(passed, "the hole diameters differ", want, got)))
    want = dict(expected["face_types"])
    got = dict(measured["face_types"])
    checks.append(_result("face_types", got == want,
                          message=_diff(got == want, "the face counts differ", want, got)))
    return checks


def _params_check(
    name: str, wanted: Mapping[str, Any], params: dict[str, str],
    *, drift: bool = False,
) -> tuple[CheckResult, tuple[str, ...]]:
    """Check the parameters that had to change or had to stay the same."""
    if not wanted:
        return _result(name, True), ()
    problems, drifted = [], []
    for key in sorted(wanted):
        want = wanted[key]
        got = params.get(key)
        if got is None or want is None or not _same_value(want, got):
            if drift:
                drifted.append(key)
            actual = "no such parameter" if got is None else repr(got)
            problems.append(f"{key}: expected {want!r}, got {actual}")
    message = "" if not problems else f"the {name} differ: " + \
        "; ".join(problems)
    return _result(name, not problems, message=message), tuple(sorted(drifted))


def _same_value(want: object, got: str) -> bool:
    """True when two parameter values are the same value."""
    expected_text = str(want).strip()
    actual_text = str(got).strip()
    try:
        numbers = (float(expected_text), float(actual_text))
    except ValueError:
        return expected_text == actual_text
    if not all(math.isfinite(number) for number in numbers):
        return expected_text == actual_text
    return abs(numbers[0] - numbers[1]) <= PARAM_FLOAT_TOL

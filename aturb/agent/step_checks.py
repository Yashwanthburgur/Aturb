"""Measure construction step expectations against verified engineering facts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from aturb.agent.construct_plan import (
    FACES_KEY_PREFIX,
    OPS,
    StepExpectation,
    is_measurable_key,
)

ABS_TOL_MM = 0.01  # starting default
REL_TOL_VOLUME = 0.001  # starting default
COUNT_TOL = 1e-9  # starting default

_BBOX_INDEX = {"bbox_x": 0, "bbox_y": 1, "bbox_z": 2}


@dataclass(frozen=True)
class StepSnapshot:
    """Measured facts for one verified revision."""

    engineering: Any = None
    single_solid: bool | None = None
    faces: Mapping[str, int] | None = None


@dataclass(frozen=True)
class StepCheck:
    """Outcome of measuring one StepExpectation against before/after facts."""

    key: str
    op: str
    expected: float | None
    measured_before: float | None
    measured_after: float | None
    passed: bool | None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "op": self.op,
            "expected": self.expected,
            "measured_before": self.measured_before,
            "measured_after": self.measured_after,
            "passed": self.passed,
            "note": self.note,
        }


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _get(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _extract(state: Any, key: str) -> float | None:
    if state is None:
        return None
    eng = state.engineering if isinstance(state, StepSnapshot) else state
    if key in _BBOX_INDEX:
        direct = _as_float(_get(eng, key))
        if direct is not None:
            return direct
        bbox = _get(eng, "bbox_size")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 3:
            return _as_float(bbox[_BBOX_INDEX[key]])
        return None
    if key in ("volume", "hole_count"):
        return _as_float(_get(eng, key))
    if key == "single_solid":
        for attr in ("single_solid", "is_single_solid"):
            val = _get(state, attr)
            if val is not None:
                return _as_float(val)
        return None
    if key.startswith(FACES_KEY_PREFIX):
        direct = _as_float(_get(state, key))
        if direct is not None:
            return direct
        faces = _get(state, "faces")
        if not isinstance(faces, Mapping):
            return None
        target = key[len(FACES_KEY_PREFIX):].lower()
        for face_name, count in faces.items():
            if str(face_name).lower() == target:
                return _as_float(count)
        return 0.0
    return None


def _tolerance(key: str, reference: float) -> float:
    if key == "volume":
        return max(ABS_TOL_MM, abs(reference) * REL_TOL_VOLUME)
    if key in _BBOX_INDEX:
        return ABS_TOL_MM
    return COUNT_TOL


def measure_expectation(
    exp: StepExpectation,
    before: Any,
    after: Any,
) -> StepCheck:
    """Judge one StepExpectation solely from measured before/after values."""
    if not is_measurable_key(exp.key):
        return StepCheck(
            exp.key, exp.op, exp.value, None, None, None, "not measurable",
        )
    if exp.op not in OPS:
        return StepCheck(
            exp.key, exp.op, exp.value, None, None, None, "unsupported op",
        )
    m_before = _extract(before, exp.key)
    m_after = _extract(after, exp.key)
    if m_after is None:
        return StepCheck(
            exp.key, exp.op, exp.value, m_before, None, None, "not measurable",
        )
    if exp.op == "=":
        if exp.value is None:
            return StepCheck(
                exp.key, exp.op, None, m_before, m_after, None, "missing expected value",
            )
        tol = _tolerance(exp.key, exp.value)
        return StepCheck(
            exp.key, exp.op, exp.value, m_before, m_after,
            abs(m_after - exp.value) <= tol, "",
        )
    if before is None or m_before is None:
        return StepCheck(
            exp.key, exp.op, exp.value, m_before, m_after, None,
            "requires before measurement",
        )
    delta = m_after - m_before
    ref = max(abs(m_before), abs(m_after))
    tol = _tolerance(exp.key, ref)
    if exp.op == "+":
        if exp.value is None:
            return StepCheck(
                exp.key, exp.op, None, m_before, m_after, None, "missing expected value",
            )
        dtol = _tolerance(exp.key, max(abs(exp.value), ref))
        return StepCheck(
            exp.key, exp.op, exp.value, m_before, m_after,
            abs(delta - exp.value) <= dtol, "",
        )
    if exp.op == "-":
        if exp.value is None:
            return StepCheck(
                exp.key, exp.op, None, m_before, m_after, None, "missing expected value",
            )
        dtol = _tolerance(exp.key, max(abs(exp.value), ref))
        return StepCheck(
            exp.key, exp.op, exp.value, m_before, m_after,
            abs((m_before - m_after) - exp.value) <= dtol, "",
        )
    if exp.op == "increase":
        return StepCheck(exp.key, exp.op, exp.value, m_before, m_after, delta > tol, "")
    if exp.op == "decrease":
        return StepCheck(exp.key, exp.op, exp.value, m_before, m_after, delta < -tol, "")
    return StepCheck(exp.key, exp.op, exp.value, m_before, m_after, abs(delta) <= tol, "")

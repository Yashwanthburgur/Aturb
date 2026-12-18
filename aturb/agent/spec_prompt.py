"""Vendor-neutral drawing-read prompt and strict structured reply parser."""

from __future__ import annotations

import math

from aturb.agent.prompt import prompt_version, strip_code_fence
from aturb.agent.spec import DrawingSpec, SpecChain, SpecDimension, SpecNotes, SpecUnknown

_PROMPT = """Read the engineering drawing as declarative data: WHAT the part is, never HOW
to model it. Do not infer unclear values. Detect first-angle vs third-angle projection
from its symbol or layout; if unclear, write unknown and NEVER guess. Record every unclear
or missing dimension under UNKNOWN:. Return no CAD modeling code, API calls, or build steps.
{tile_block}
Reply only in this strict format:
SUMMARY: <one sentence describing the part>
NOTES:
material: <text or unknown>
thickness_mm: <number or unknown>
units: <mm | in | unknown>
projection_angle: <first | third | unknown>
scale: <text or unknown>
hole_count: <integer or unknown>
hole_diameters_mm: <comma-separated numbers or none>
DIMENSION:
id: <short_snake_id>
feature: <feature description>
value: <number>
unit: <mm | deg | in | count>
tolerance: <e.g. +/-0.1 or none>
view: <front | top | right | iso | flat | detail | unknown>
confidence: <high | medium | low>
Prefer these canonical dimension ids when applicable so repeated reads use the same
names: overall_length, overall_width, overall_height, thickness, hole_diameter,
hole_spacing_x, hole_spacing_y, flange_height, bend_radius.
CHAIN: <total_id> = <part_id_1> + <part_id_2>
UNKNOWN: <field> | <question for the engineer>
Only emit UNKNOWN: for genuinely missing, illegible, or conflicting manufacturing
specs; do not ask redundant questions about standard callouts already defined on the
sheet (for example, do not ask if a THRU hole passes through the stated thickness).
Repeat DIMENSION:, CHAIN:, and UNKNOWN: records as needed. Use no other text."""


def compose_drawing_read_prompt(
        *, tile_labels: tuple[str, ...] = (), feedback: str = "") -> str:
    """Compose one read request with optional tile map and repair feedback."""
    tile_block = ""
    if tile_labels:
        tile_block = "Images in order: " + ", ".join(tile_labels) + ".\n"
    prompt = _PROMPT.format(tile_block=tile_block)
    if feedback.strip():
        prompt += ("\n\nYour previous reply could not be parsed:\n" + feedback.strip()
                   + "\nReply again in the exact format.")
    return prompt


def spec_prompt_version() -> str:
    return prompt_version(_PROMPT)


class SpecParseError(ValueError):
    def __init__(self, errors) -> None:
        self.errors = (errors,) if isinstance(errors, str) else tuple(errors)
        super().__init__("drawing reply could not be parsed:\n- " + "\n- ".join(self.errors))


def _float(value: str, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric, got {value!r}") from exc
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _parse_notes(data: dict[str, str], errors: list[str]) -> SpecNotes:
    values = {"material": "unknown", "thickness_mm": None, "units": "unknown",
              "projection_angle": "unknown", "scale": "unknown", "hole_count": None,
              "hole_diameters_mm": ()}
    for key, raw in data.items():
        text = raw.strip()
        if key not in values:
            errors.append(f"unknown NOTES field {key!r}")
        elif key in {"material", "units", "projection_angle", "scale"}:
            values[key] = text or "unknown"
        elif key == "thickness_mm":
            if text.lower() != "unknown":
                try:
                    values[key] = _float(text, "thickness_mm")
                except ValueError as exc:
                    errors.append(str(exc))
        elif key == "hole_count":
            if text.lower() != "unknown":
                try:
                    values[key] = int(text)
                except ValueError:
                    errors.append(
                        f"hole_count must be an integer, got {text!r}")
        elif key == "hole_diameters_mm" and text.lower() not in {"none", "unknown", ""}:
            diameters = []
            for item in text.split(","):
                try:
                    diameters.append(_float(item.strip(), "hole diameter"))
                except ValueError as exc:
                    errors.append(str(exc))
            values[key] = tuple(diameters)
    try:
        return SpecNotes(**values)
    except ValueError as exc:
        errors.append(str(exc))
        return SpecNotes()


def parse_drawing_read_reply(
        text: str, *, source_file: str = "", prompt_version: str = "") -> DrawingSpec:
    """Parse all records and raise one repairable error containing every problem."""
    cleaned = strip_code_fence(text).strip() if isinstance(text, str) else ""
    errors: list[str] = []
    summary, section = "", ""
    note_data: dict[str, str] = {}
    dimensions: list[SpecDimension] = []
    chains: list[SpecChain] = []
    unknowns: list[SpecUnknown] = []
    current: dict[str, str] | None = None

    def flush_dimension() -> None:
        nonlocal current
        if current is None:
            return
        missing = [key for key in (
            "id", "feature", "value", "unit") if not current.get(key)]
        if missing:
            errors.append(f"DIMENSION block is missing: {', '.join(missing)}")
        else:
            try:
                value = _float(current["value"],
                               f"dimension {current['id']} value")
                dimensions.append(SpecDimension(
                    current["id"], current["feature"], value, current["unit"],
                    "" if current.get("tolerance", "").lower() == "none" else current.get(
                        "tolerance", ""), current.get("view", "unknown"),
                    current.get("confidence", "medium")))
            except ValueError as exc:
                errors.append(str(exc))
        current = None

    for number, raw in enumerate(cleaned.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("SUMMARY:"):
            flush_dimension()
            summary, section = line[8:].strip(), ""
        elif line == "NOTES:":
            flush_dimension()
            section = "notes"
        elif line == "DIMENSION:":
            flush_dimension()
            current, section = {}, "dimension"
        elif line.startswith("CHAIN:"):
            flush_dimension()
            section = ""
            body = line[6:].strip()
            if "=" not in body:
                errors.append(f"line {number}: CHAIN must contain =")
                continue
            total, parts_text = (part.strip() for part in body.split("=", 1))
            try:
                chains.append(SpecChain(total, tuple(
                    part.strip() for part in parts_text.split("+") if part.strip())))
            except ValueError as exc:
                errors.append(f"line {number}: {exc}")
        elif line.startswith("UNKNOWN:"):
            flush_dimension()
            section = ""
            field, separator, question = line[8:].strip().partition("|")
            if not separator or not field.strip() or not question.strip():
                errors.append(
                    f"line {number}: UNKNOWN must be field | question")
            else:
                unknowns.append(SpecUnknown(
                    f"u{len(unknowns) + 1}", field.strip(), question.strip()))
        elif ":" in line and section in {"notes", "dimension"}:
            key, value = (part.strip() for part in line.split(":", 1))
            if section == "notes":
                note_data[key] = value
            elif current is not None and key in {
                    "id", "feature", "value", "unit", "tolerance", "view", "confidence"}:
                current[key] = value
            else:
                errors.append(
                    f"line {number}: unknown DIMENSION field {key!r}")
        else:
            errors.append(f"line {number}: unrecognized content {line!r}")
    flush_dimension()
    if not summary:
        errors.append("SUMMARY: is required")
    if not dimensions and not unknowns:
        errors.append("at least one valid DIMENSION: or UNKNOWN: is required")
    notes = _parse_notes(note_data, errors)
    if errors:
        raise SpecParseError(errors)
    return DrawingSpec("pending", source_file, summary, notes, tuple(dimensions),
                       tuple(chains), tuple(unknowns), prompt_version)

"""Plan an incremental, verified construction without naming a backend."""

from __future__ import annotations

import json
import math
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from aturb.agent.prompt import parse_question
from aturb.agent.record import toml_string
from aturb.agent.run import compute_cost_usd
from aturb.agent.trace import TracedModelClient
from aturb.agent.types import ModelRequest
from aturb.workspace.io import atomic_write_text

MIN_PLAN_STEPS = 1  # starting default
MAX_PLAN_STEPS = 8  # starting default

MEASURABLE_KEYS = (
    "hole_count", "bbox_x", "bbox_y", "bbox_z", "volume", "single_solid",
)
FACES_KEY_PREFIX = "faces_"
OPS = ("=", "+", "-", "increase", "decrease", "unchanged")


def is_measurable_key(key: str) -> bool:
    """True when a key names a built-in measured fact or a faces_<type> count."""
    if not isinstance(key, str):
        return False
    if key in MEASURABLE_KEYS:
        return True
    return key.startswith(FACES_KEY_PREFIX) and len(key) > len(FACES_KEY_PREFIX)


@dataclass(frozen=True)
class StepExpectation:
    """One neutral, measurable expectation attached to a construction plan step."""

    key: str
    op: str
    value: float | None = None


@dataclass(frozen=True)
class ConstructionStep:
    step_id: str
    title: str
    instruction: str
    verify_focus: str = ""
    expect: tuple[StepExpectation, ...] = ()


@dataclass(frozen=True)
class ConstructionPlan:
    part_id: str
    summary: str
    steps: tuple[ConstructionStep, ...]
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlanResult:
    ok: bool
    plan: ConstructionPlan | None
    raw_text: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    stop_reason: str
    error: str = ""


def build_plan_prompt(requirement: str, part_id: str,
                      max_steps: int = MAX_PLAN_STEPS) -> str:
    """Ask for an ordered plan of independently verifiable build steps."""
    if max_steps < 2:
        raise ValueError("max_steps must be at least 2")
    return f"""Decompose this mechanical requirement into 2..{max_steps} ordered,
self-contained, verifiable build steps for part {part_id}.

Every step's instruction MUST be completely self-contained: it must carry every
exact numeric dimension, angle, radius, spacing, and symmetry rule needed for
THAT step alone, so the step can be executed without reading the requirement or
any other step. Never refer to "the requirement", "as specified", or another
step for missing numbers.

Never mention deferred features or their dimensions inside an earlier step's
instruction. step_01 describes ONLY the base solid and must never mention later
holes, cutouts, ears, reliefs, or flat-blank dimensions. Each later step may
mention only its own feature group plus the fact that earlier geometry is
preserved.

Keep step_01 intentionally minimal: only the simple primary body or main
cross-section as one valid solid with a clean parametric PARAMS block. Split
complex multi-bend or multi-feature parts into clean, small atomic steps (for
example: base profile, then shoulders or lips, then holes and slots, then
reliefs, then ears, then fillets or chamfers last). Each later step adds one
cohesive feature group on the previous verified revision. Do not rewrite
unrelated parameters or repeat earlier work.

When the requirement names a manufacturing process or geometry family that
dictates how the base feature must be built (for example bent or formed sheet
metal with flanges or bends), step_01's self-contained instruction MUST keep
that context explicitly (for example "Sheet-metal base plate: 80 mm x 40 mm x
2 mm thick ...") instead of stripping it down to a generic "Base plate", so
later steps start from a bend-compatible base solid.

Return strict JSON in one fenced ```json block with this shape:
{{"summary": "short plan summary", "steps": [{{"title": "step title",
"instruction": "complete build instruction", "verify_focus": "what to verify"}}]}}

Each step may also include an optional `"expect"` list of measurable checks using
only whitelisted keys (`hole_count`, `bbox_x`, `bbox_y`, `bbox_z`, `volume`,
`single_solid`, or `faces_<type>`) and ops (`=`, `+`, `-`, `increase`,
`decrease`, `unchanged`). Omit `"value"` for `increase`/`decrease`/`unchanged`.
Example:
`"expect": [{{"key": "hole_count", "op": "+", "value": 4}},
{{"key": "single_solid", "op": "=", "value": 1}}]`

If a critical blocking ambiguity prevents planning, reply with one line starting
with ASK: followed by one short question and no JSON.

Requirement:
{requirement.strip()}
"""


def parse_plan_response(text: str, part_id: str,
                        max_steps: int = MAX_PLAN_STEPS) -> ConstructionPlan:
    """Parse and validate a fenced or raw JSON construction plan."""
    data = _json_object(text)
    if not isinstance(data, dict):
        raise ValueError("the plan response is not a JSON object")
    return _plan_from_data(data, part_id, max_steps)


def _json_object(text: str) -> dict:
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(
        1) if fenced else text[text.find("{"):text.rfind("}") + 1]
    if not candidate.strip().startswith("{"):
        raise ValueError("the plan response contains no JSON object")
    try:
        return json.loads(candidate)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(f"the plan response is invalid JSON: {exc}") from exc


def _parse_step_expect(raw: object, step_id: str,
                       notes: list[str]) -> tuple[StepExpectation, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        notes.append(f"{step_id}: dropped non-list expect field")
        return ()
    parsed: list[StepExpectation] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            notes.append(f"{step_id}: dropped expect[{idx}] (not an object)")
            continue
        key = str(entry.get("key", "")).strip()
        op = str(entry.get("op", "")).strip()
        if not is_measurable_key(key):
            notes.append(f"{step_id}: dropped unmeasurable key {key!r}")
            continue
        if op not in OPS:
            notes.append(
                f"{step_id}: dropped unsupported op {op!r} for {key!r}")
            continue
        raw_val = entry.get("value")
        value: float | None = None
        if op in {"=", "+", "-"}:
            if key == "single_solid" and op == "=" and isinstance(raw_val, bool):
                value = 1.0 if raw_val else 0.0
            elif isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                notes.append(
                    f"{step_id}: dropped {key!r} {op!r} (numeric value required)")
                continue
            elif not math.isfinite(float(raw_val)):
                notes.append(
                    f"{step_id}: dropped {key!r} {op!r} (non-finite value)")
                continue
            else:
                value = float(raw_val)
        parsed.append(StepExpectation(key=key, op=op, value=value))
    return tuple(parsed)


def _plan_from_data(data: dict, part_id: str, max_steps: int) -> ConstructionPlan:
    if not part_id.strip():
        raise ValueError("the plan part_id must not be empty")
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("the plan must contain a non-empty steps list")
    if not MIN_PLAN_STEPS <= len(steps) <= max_steps:
        raise ValueError(
            f"the plan must contain {MIN_PLAN_STEPS}..{max_steps} steps")
    notes: list[str] = []
    raw_notes = data.get("notes")
    if isinstance(raw_notes, list):
        for item in raw_notes:
            if isinstance(item, str):
                notes.append(item)
    result = []
    for index, item in enumerate(steps, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"step {index} is not an object")
        title = str(item.get("title", "")).strip()
        instruction = str(item.get("instruction", "")).strip()
        if not title or not instruction:
            raise ValueError(
                f"step {index} needs a non-empty title and instruction")
        step_id = f"step_{index:02d}"
        expect = _parse_step_expect(item.get("expect"), step_id, notes)
        result.append(ConstructionStep(
            step_id=step_id, title=title, instruction=instruction,
            verify_focus=str(item.get("verify_focus", "")).strip(),
            expect=expect))
    return ConstructionPlan(
        part_id=part_id, summary=str(data.get("summary", "")).strip(),
        steps=tuple(result), notes=tuple(notes))


def plan_construction(requirement: str, part_id: str, client, settings: dict, *,
                      max_steps: int = MAX_PLAN_STEPS, trace=None) -> PlanResult:
    """Make one planning call and return a result instead of raising."""
    if trace is not None:
        trace.record("plan", "plan_start", "Planning construction", "running",
                     payload={"part_id": part_id, "max_steps": max_steps})
        client = TracedModelClient(
            client, trace, phase="plan", role="planner", settings=settings)

    def finish(result: PlanResult) -> PlanResult:
        if trace is not None:
            plan = result.plan
            trace.record("plan", "plan_done",
                         f"Plan ready · {len(plan.steps)} steps" if plan else
                         f"Planning {result.stop_reason}",
                         "ok" if result.ok else
                         ("warn" if result.stop_reason == "question" else "error"),
                         payload={"summary": plan.summary if plan else "",
                                  "steps": [{"step_id": step.step_id, "title": step.title,
                                             "instruction": step.instruction,
                                             "verify_focus": step.verify_focus}
                                            for step in plan.steps] if plan else [],
                                  "stop_reason": result.stop_reason,
                                  "error": result.error})
        return result

    prompt = build_plan_prompt(requirement, part_id, max_steps)
    request = ModelRequest(
        prompt=prompt, model=str(settings["model"]),
        max_output_tokens=int(settings["max_output_tokens"]))
    try:
        response = client.complete(request)
    except Exception as exc:
        return finish(PlanResult(False, None, "", 0, 0, 0.0, "model_error", str(exc)))
    cost = compute_cost_usd(
        response.input_tokens, response.output_tokens,
        float(settings.get("input_price_per_mtok", 0.0)),
        float(settings.get("output_price_per_mtok", 0.0)))
    question = parse_question(response.text)
    if question is not None:
        return finish(PlanResult(
            False, None, response.text, response.input_tokens,
            response.output_tokens, cost, "question", question))
    try:
        plan = parse_plan_response(response.text, part_id, max_steps)
    except ValueError as exc:
        return finish(PlanResult(
            False, None, response.text, response.input_tokens,
            response.output_tokens, cost, "parse_error", str(exc)))
    return finish(PlanResult(True, plan, response.text, response.input_tokens,
                             response.output_tokens, cost, "planned"))


def save_plan(plan: ConstructionPlan, path: Path) -> Path:
    """Write a deterministic LF TOML plan."""
    lines = [f"part_id = {toml_string(plan.part_id)}",
             f"summary = {toml_string(plan.summary)}"]
    if plan.notes:
        lines.append(
            f"notes = [{', '.join(toml_string(n) for n in plan.notes)}]")
    for step in plan.steps:
        lines.extend(["", "[[steps]]", f"step_id = {toml_string(step.step_id)}",
                      f"title = {toml_string(step.title)}",
                      f"instruction = {toml_string(step.instruction)}",
                      f"verify_focus = {toml_string(step.verify_focus)}"])
        if step.expect:
            items = []
            for exp in step.expect:
                parts = [
                    f"key = {toml_string(exp.key)}", f"op = {toml_string(exp.op)}"]
                if exp.value is not None:
                    parts.append(f"value = {exp.value!r}")
                items.append("{" + ", ".join(parts) + "}")
            lines.append(f"expect = [{', '.join(items)}]")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, "\n".join(lines) + "\n")
    return path


def load_plan(path: Path) -> ConstructionPlan:
    """Read a TOML plan and apply the same validation as the JSON parser."""
    try:
        with Path(path).open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"the plan file is invalid: {exc}") from exc
    part_id = data.get("part_id")
    if not isinstance(part_id, str):
        raise ValueError("the plan file needs a string part_id")
    return _plan_from_data(data, part_id, MAX_PLAN_STEPS)

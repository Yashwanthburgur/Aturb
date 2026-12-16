"""Prompt composition and reply parsing for the visual critic.

The critic is a vision model call, not an agent. It reads a contact sheet of
rendered views and reports clear geometric discrepancies against the stated
requirement. The reply format is strict so the caller can parse it without
guessing. Nothing here names a CAD system or a CAD API.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from aturb.agent.prompt import prompt_version

SEVERITIES = ("high", "medium", "low")
VIEWS = ("iso", "front", "top", "right", "sheet", "multiple")

_PROMPT_TEMPLATE = """You are a visual critic for a CAD part. You are shown a 2x2 contact sheet
of rendered views of one part: iso (top-left), front (top-right),
top (bottom-left), right (bottom-right). Each tile is labelled.

Requirement:
{requirement}
{step_block}{measured_block}
Inspect the renders strictly against the requirement. Report ONLY clear
geometric discrepancies:
- wrong bend or flange axis
- wrong bend direction
- missing or extra features
- holes on the wrong face
- missing fillet or chamfer
- gross proportion mismatch

Do NOT report shading, tessellation, lighting, anti-aliasing, or rendering
artifacts. Do NOT report stylistic preferences. If the part matches the
requirement, say so.

Reply in exactly one of these two formats and nothing else.

If there is no clear discrepancy:
VERDICT: PASS

If there is at least one clear discrepancy:
VERDICT: ISSUES
FINDING:
severity: high | medium | low
view: iso | front | top | right | sheet | multiple
feature: <short feature name>
observation: <concrete geometric discrepancy seen in the renders>
suggested_fix: <what must change in geometric terms, never CAD API calls>

Repeat the FINDING block for each discrepancy. Use only the allowed severity
and view values. Do not add any other text."""


def critic_prompt_version() -> str:
    """Return the version of the critic prompt template."""
    return prompt_version(_PROMPT_TEMPLATE)


class CriticParseError(ValueError):
    """Raised when a critic reply cannot be parsed."""


@dataclass(frozen=True)
class CriticFinding:
    """One clear geometric discrepancy found in the renders."""

    severity: str
    view: str
    feature: str
    observation: str
    suggested_fix: str

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(
                f"severity must be one of {SEVERITIES}, got {self.severity!r}")
        if self.view not in VIEWS:
            raise ValueError(
                f"view must be one of {VIEWS}, got {self.view!r}")
        for name in ("feature", "observation", "suggested_fix"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must not be empty")

    def to_dict(self) -> dict:
        return {"severity": self.severity, "view": self.view,
                "feature": self.feature, "observation": self.observation,
                "suggested_fix": self.suggested_fix}

    @classmethod
    def from_dict(cls, data: dict) -> "CriticFinding":
        if not isinstance(data, dict):
            raise ValueError("a finding must be a mapping")
        return cls(
            severity=str(data.get("severity", "")).strip().lower(),
            view=str(data.get("view", "")).strip().lower(),
            feature=str(data.get("feature", "")).strip(),
            observation=str(data.get("observation", "")).strip(),
            suggested_fix=str(data.get("suggested_fix", "")).strip(),
        )


def compose_critic_prompt(requirement: str, step_title: str = "",
                          step_description: str = "",
                          measured_summary: str = "") -> str:
    """Compose the critic prompt for one requirement."""
    requirement = (requirement or "").strip()
    if not requirement:
        raise ValueError("the requirement must not be empty")
    step_block = ""
    if step_title.strip() or step_description.strip():
        lines = ["", "Step:"]
        if step_title.strip():
            lines.append(f"title: {step_title.strip()}")
        if step_description.strip():
            lines.append(f"description: {step_description.strip()}")
        step_block = "\n".join(lines) + "\n"
    measured_block = ""
    if measured_summary.strip():
        measured_block = f"\nMeasured facts (neutral, no CAD names):\n{measured_summary.strip()}\n"
    return _PROMPT_TEMPLATE.format(
        requirement=requirement, step_block=step_block,
        measured_block=measured_block)


_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$", re.MULTILINE)
_FINDING_SPLIT = re.compile(r"(?im)^\s*FINDING\s*:\s*$")
_FIELD = re.compile(
    r"(?im)^\s*(severity|view|feature|observation|suggested_fix)\s*:\s*(.*?)\s*$")


def _strip_fences(text: str) -> str:
    return _FENCE.sub("", text).strip()


def parse_critic_reply(text: str) -> tuple[tuple[CriticFinding, ...], str]:
    """Parse a critic reply into findings and a summary.

    Returns ``((), "No visual discrepancies found.")`` for a PASS verdict.
    Raises :class:`CriticParseError` when the reply cannot be parsed.
    """
    if not isinstance(text, str) or not text.strip():
        raise CriticParseError("the critic reply is empty")
    cleaned = _strip_fences(text)
    verdict = re.search(r"(?im)^\s*VERDICT\s*:\s*(PASS|ISSUES)\s*$", cleaned)
    if verdict is None:
        raise CriticParseError("the critic reply has no VERDICT line")
    if verdict.group(1).upper() == "PASS":
        return (), "No visual discrepancies found."
    body = cleaned[verdict.end():]
    blocks = _FINDING_SPLIT.split(body)
    findings: list[CriticFinding] = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        fields = {m.group(1).lower(): m.group(2).strip()
                  for m in _FIELD.finditer(block)}
        missing = [name for name in ("severity", "view", "feature",
                                     "observation", "suggested_fix")
                   if not fields.get(name)]
        if missing:
            raise CriticParseError(
                f"a FINDING block is missing: {', '.join(missing)}")
        try:
            findings.append(CriticFinding(
                severity=fields["severity"].lower(),
                view=fields["view"].lower(),
                feature=fields["feature"],
                observation=fields["observation"],
                suggested_fix=fields["suggested_fix"]))
        except ValueError as exc:
            raise CriticParseError(str(exc)) from exc
    if not findings:
        raise CriticParseError(
            "the critic reply has VERDICT: ISSUES but no FINDING blocks")
    return tuple(findings), f"{len(findings)} visual discrepancy(ies) found."

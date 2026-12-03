"""Advisory drift warnings for edits that change parameters the instruction did not mention.

The warnings are advisory only: they never block an edit, never mutate the
report and never raise. They are appended to the change report's warnings so
the CLI and the viewer render them alongside the other advisory findings.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aturb.agent.change_report import ChangeReport

IGNORED_PARAM_TOKENS = frozenset({"mm", "deg"})


def drift_warnings(report: ChangeReport, instruction: str) -> tuple[str, ...]:
    """Return one advisory line per changed parameter the instruction did not mention."""
    warnings: list[str] = []
    lowered = instruction.lower()
    for name, before, after in report.param_changes:
        if _mentioned(name, after, lowered, instruction):
            continue
        warnings.append(
            f"{name} changed ({before} -> {after}) but the instruction did not mention it")
    return tuple(warnings)


def _mentioned(name: str, after: str, lowered: str, instruction: str) -> bool:
    """True when the instruction mentions the parameter by name, value or integer."""
    tokens = [tok for tok in str(name).lower().split("_")
              if tok not in IGNORED_PARAM_TOKENS and len(tok) >= 2]
    for tok in tokens:
        if tok in lowered:
            return True
    after_text = str(after).strip().lower()
    if after_text and after_text in lowered:
        return True
    try:
        val = float(after)
    except (ValueError, TypeError):
        return False
    if not math.isfinite(val) or not val.is_integer():
        return False
    return re.search(rf"(?<![0-9.]){int(val)}(?![0-9.])", instruction) is not None

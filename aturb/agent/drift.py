"""Advisory drift classification for edits that change unmentioned parameters.

The advisories are non-blocking: they never block an edit, never mutate the
report and never raise during classification. Changed parameters not mentioned
in the edit instruction are classified as either:

- ``coupled_declared``: declared as coupled to a mentioned changed driver in
  ``[drift.coupled]`` (workspace ``aturb.toml`` / ``drift.toml`` or config), or
  referencing a mentioned changed driver in its ``# --- PARAMS ---`` expression.
- ``drift``: unexplained unmentioned parameter change.
"""

from __future__ import annotations

import math
import re
import tomllib
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aturb.agent.params import extract_params

if TYPE_CHECKING:
    from aturb.agent.change_report import ChangeReport

IGNORED_PARAM_TOKENS = frozenset({"mm", "deg"})
DRIFT_KINDS = frozenset({"drift", "coupled_declared"})
WORKSPACE_DRIFT_FILES = ("aturb.toml", "drift.toml")
_IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


@dataclass(frozen=True)
class DriftConfig:
    """Declared driver-to-derived parameter coupling map."""

    coupled: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class DriftAdvisory:
    """One classified unmentioned parameter change."""

    param: str
    before: str
    after: str
    kind: str
    driver: str = ""
    message: str = ""

    def to_dict(self) -> dict[str, str]:
        """Return a TOML- and JSON-friendly dictionary."""
        return {
            "param": self.param,
            "before": self.before,
            "after": self.after,
            "kind": self.kind,
            "driver": self.driver,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DriftAdvisory:
        """Build a DriftAdvisory from a serialized mapping."""
        if not isinstance(data, Mapping):
            raise ValueError("drift advisory entry must be a mapping")
        kind = str(data.get("kind", "")).strip()
        if kind not in DRIFT_KINDS:
            raise ValueError(f"unsupported drift advisory kind: {kind!r}")
        param = str(data.get("param", "")).strip()
        if not param:
            raise ValueError("drift advisory entry is missing 'param'")
        return cls(
            param=param,
            before=str(data.get("before", "")),
            after=str(data.get("after", "")),
            kind=kind,
            driver=str(data.get("driver", "")),
            message=str(data.get("message", "")),
        )


def parse_drift_config(data: Mapping[str, Any] | None) -> DriftConfig:
    """Parse ``[drift.coupled]`` from a parsed TOML mapping."""
    if not data:
        return DriftConfig()
    drift_section = data.get("drift")
    if drift_section is None:
        return DriftConfig()
    if not isinstance(drift_section, Mapping):
        raise ValueError("[drift] section must be a table")
    raw_coupled = drift_section.get("coupled")
    if raw_coupled is None:
        return DriftConfig()
    if not isinstance(raw_coupled, Mapping):
        raise ValueError("[drift.coupled] section must be a table")
    coupled: dict[str, tuple[str, ...]] = {}
    for driver, targets in raw_coupled.items():
        driver_name = str(driver).strip()
        if not driver_name:
            raise ValueError("[drift.coupled] driver name must not be empty")
        if isinstance(targets, str):
            raw_list = [targets]
        elif isinstance(targets, (list, tuple)):
            raw_list = list(targets)
        else:
            raise ValueError(
                f"[drift.coupled].{driver_name} must be a list of parameter names"
            )
        cleaned: list[str] = []
        for item in raw_list:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    f"[drift.coupled].{driver_name} entries must be non-empty strings"
                )
            cleaned.append(item.strip())
        coupled[driver_name] = tuple(cleaned)
    return DriftConfig(coupled=coupled)


def load_workspace_drift_config(workspace_dir: Path | None) -> DriftConfig:
    """Load and merge ``[drift.coupled]`` from workspace ``aturb.toml`` / ``drift.toml``."""
    if workspace_dir is None:
        return DriftConfig()
    root = Path(workspace_dir)
    loaded: list[DriftConfig] = []
    for filename in WORKSPACE_DRIFT_FILES:
        candidate = root / filename
        if candidate.is_file():
            try:
                with candidate.open("rb") as handle:
                    data = tomllib.load(handle)
            except (OSError, tomllib.TOMLDecodeError) as exc:
                raise ValueError(
                    f"invalid drift config at {candidate}: {exc}") from exc
            loaded.append(parse_drift_config(data))
    return merge_drift_configs(*loaded)


def merge_drift_configs(*configs: DriftConfig | None) -> DriftConfig:
    """Merge multiple DriftConfig tables preserving order and deduplicating targets."""
    merged: dict[str, list[str]] = {}
    for cfg in configs:
        if cfg is None:
            continue
        for driver, targets in cfg.coupled.items():
            bucket = merged.setdefault(driver, [])
            for target in targets:
                if target not in bucket:
                    bucket.append(target)
    return DriftConfig(coupled={k: tuple(v) for k, v in merged.items()})


def classify_drift(
    report: ChangeReport,
    instruction: str,
    *,
    config: DriftConfig | None = None,
    before_source: str = "",
    after_source: str = "",
) -> tuple[DriftAdvisory, ...]:
    """Classify unmentioned changed parameters as ``drift`` or ``coupled_declared``."""
    lowered = instruction.lower()
    mentioned: dict[str, str] = {}
    for name, _before, after in report.param_changes:
        if _mentioned(name, after, lowered, instruction):
            mentioned[name.upper()] = name

    edges = _coupling_edges(config, before_source, after_source)
    coupled_by = _propagate_drivers(mentioned, edges)

    advisories: list[DriftAdvisory] = []
    for name, before, after in report.param_changes:
        key = name.upper()
        if key in mentioned:
            continue
        driver = coupled_by.get(key)
        if driver is not None:
            advisories.append(DriftAdvisory(
                param=name,
                before=before,
                after=after,
                kind="coupled_declared",
                driver=driver,
                message=(
                    f"{name} changed ({before} -> {after}) as a coupled "
                    f"parameter of {driver}"
                ),
            ))
        else:
            advisories.append(DriftAdvisory(
                param=name,
                before=before,
                after=after,
                kind="drift",
                driver="",
                message=(
                    f"{name} changed ({before} -> {after}) "
                    "but the instruction did not mention it"
                ),
            ))
    return tuple(advisories)


def drift_warnings(
    report: ChangeReport,
    instruction: str,
    *,
    config: DriftConfig | None = None,
    before_source: str = "",
    after_source: str = "",
) -> tuple[str, ...]:
    """Return one advisory line per unexplained unmentioned parameter change."""
    advisories = classify_drift(
        report,
        instruction,
        config=config,
        before_source=before_source,
        after_source=after_source,
    )
    return tuple(item.message for item in advisories if item.kind == "drift")


def _coupling_edges(
    config: DriftConfig | None,
    before_source: str,
    after_source: str,
) -> dict[str, set[str]]:
    """Return uppercase driver -> set of uppercase derived parameter names."""
    edges: dict[str, set[str]] = {}
    if config is not None:
        for driver, targets in config.coupled.items():
            bucket = edges.setdefault(driver.upper(), set())
            for target in targets:
                bucket.add(target.upper())
    for source in (before_source, after_source):
        if not source:
            continue
        entries = extract_params(source)
        known = {entry.name.upper() for entry in entries}
        for entry in entries:
            target = entry.name.upper()
            for ident in _IDENT_RE.findall(entry.value):
                ref = ident.upper()
                if ref in known and ref != target:
                    edges.setdefault(ref, set()).add(target)
    return edges


def _propagate_drivers(
    mentioned: Mapping[str, str],
    edges: Mapping[str, set[str]],
) -> dict[str, str]:
    """Return uppercase derived param -> original driver name via BFS."""
    coupled_by: dict[str, str] = {}
    queue: deque[tuple[str, str]] = deque(
        (key, original) for key, original in mentioned.items()
    )
    seen = set(mentioned.keys())
    while queue:
        current, root_driver = queue.popleft()
        for target in sorted(edges.get(current, ())):
            if target in seen:
                continue
            seen.add(target)
            coupled_by[target] = root_driver
            queue.append((target, root_driver))
    return coupled_by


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

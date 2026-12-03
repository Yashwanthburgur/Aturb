"""Portable TOML summaries for repeated edit and chain evaluations."""

from __future__ import annotations

import json
import statistics
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from aturb.workspace.io import atomic_write_text

if TYPE_CHECKING:
    from aturb.evals.chain_runner import ChainRunRecord
    from aturb.evals.edit_runner import EditRunRecord


def write_edit_summary(
    results_dir: Path,
    records: Sequence[tuple[int, EditRunRecord]],
    repeats: int,
) -> Path:
    """Write the summary of repeated single-part edit runs."""
    lines = _common_lines("edits", records, repeats, "task_id", "tasks")
    for repeat, record in records:
        lines += ["", "[[runs]]",
                  f"repeat = {repeat}",
                  f"task_id = {_string(record.task_id)}",
                  f"status = {_string(record.status)}",
                  f"passed = {str(record.passed).lower()}",
                  f"score = {float(record.score)!r}",
                  f"attempts = {record.attempts}",
                  f"input_tokens = {record.input_tokens}",
                  f"output_tokens = {record.output_tokens}",
                  f"cost_usd = {_rounded(record.cost_usd)}",
                  f"stop_reason = {_string(record.stop_reason)}",
                  f"failed_checks = {_string_list(record.failed_checks)}",
                  f"drifted_params = {_string_list(record.drifted_params)}"]
    return _write(results_dir, lines)


def write_chain_summary(
    results_dir: Path,
    records: Sequence[tuple[int, ChainRunRecord]],
    repeats: int,
) -> Path:
    """Write the summary of repeated multi-step chain runs."""
    lines = _common_lines("chains", records, repeats, "chain_id", "chains")
    for repeat, record in records:
        lines += ["", "[[runs]]",
                  f"repeat = {repeat}",
                  f"chain_id = {_string(record.chain_id)}",
                  f"status = {_string(record.status)}",
                  f"passed = {str(record.passed).lower()}",
                  f"score = {float(record.score)!r}",
                  f"steps_passed = {record.steps_passed}",
                  f"total_steps = {record.total_steps}",
                  f"first_failed_step = {_string(record.first_failed_step)}",
                  f"attempts = {record.attempts}",
                  f"input_tokens = {record.input_tokens}",
                  f"output_tokens = {record.output_tokens}",
                  f"cost_usd = {_rounded(record.cost_usd)}",
                  f"stop_reason = {_string(record.stop_reason)}"]
    return _write(results_dir, lines)


def _common_lines(
    kind: str,
    records: Sequence[tuple[int, Any]],
    repeats: int,
    id_field: str,
    count_field: str,
) -> list[str]:
    identifiers = [getattr(record, id_field) for _, record in records]
    scores = [record.score for _, record in records]
    lines = [
        f"kind = {_string(kind)}", f"repeats = {repeats}",
        f"{count_field} = {len(set(identifiers))}",
        f"total_runs = {len(records)}",
        f"passed = {sum(r.status == 'pass' for _, r in records)}",
        f"failed = {sum(r.status == 'fail' for _, r in records)}",
        f"errored = {sum(r.status == 'error' for _, r in records)}",
        f"mean_score = {_rounded(statistics.fmean(scores) if scores else 0.0)}",
        f"input_tokens = {sum(r.input_tokens for _, r in records)}",
        f"output_tokens = {sum(r.output_tokens for _, r in records)}",
        f"cost_usd = {_rounded(sum(r.cost_usd for _, r in records))}",
    ]
    for identifier in sorted(set(identifiers)):
        group = [r for _, r in records if getattr(r, id_field) == identifier]
        values = [record.score for record in group]
        lines += ["", "[[spread]]", f"{id_field} = {_string(identifier)}",
                  f"run_count = {len(group)}",
                  f"pass_count = {sum(r.passed for r in group)}",
                  f"min_score = {_rounded(min(values))}",
                  f"median_score = {_rounded(statistics.median(values))}",
                  f"max_score = {_rounded(max(values))}"]
    return lines


def _write(results_dir: Path, lines: list[str]) -> Path:
    results_dir = Path(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    tomllib.loads(text)
    return atomic_write_text(results_dir / "summary.toml", text)


def _rounded(value: float) -> str:
    return repr(round(float(value), 6))


def _string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _string_list(values: Sequence[str]) -> str:
    return "[" + ", ".join(_string(value) for value in values) + "]"

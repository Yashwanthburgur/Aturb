"""Score D4 off-the-shelf agent baseline runs (P24-18 / ADR-0024)."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

ALLOWED_STATUSES = frozenset({"passed", "failed", "error", "waived"})


@dataclass(frozen=True)
class D4RunRecord:
    task_id: str
    status: str
    score: float
    elapsed_s: float = 0.0
    model: str = ""
    notes: str = ""


def load_runs(path: Path) -> list[D4RunRecord]:
    """Load D4 run records from a JSONL file."""
    records: list[D4RunRecord] = []
    raw_lines = Path(path).read_text(encoding="utf-8").splitlines()
    for lineno, raw in enumerate(raw_lines, start=1):
        line = raw.strip()
        if not line:
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise ValueError(f"line {lineno}: expected JSON object")
        task_id = str(item.get("task_id", "")).strip()
        if not task_id:
            raise ValueError(f"line {lineno}: missing task_id")
        status = str(item.get("status", "")).strip()
        if status not in ALLOWED_STATUSES:
            raise ValueError(f"line {lineno}: invalid status {status!r}")
        score_raw = item.get("score", 0.0)
        if isinstance(score_raw, bool) or not isinstance(score_raw, (int, float)):
            raise ValueError(f"line {lineno}: invalid score {score_raw!r}")
        elapsed_raw = item.get("elapsed_s", 0.0)
        if isinstance(elapsed_raw, bool) or not isinstance(elapsed_raw, (int, float)):
            raise ValueError(
                f"line {lineno}: invalid elapsed_s {elapsed_raw!r}")
        records.append(D4RunRecord(
            task_id=task_id,
            status=status,
            score=float(score_raw),
            elapsed_s=float(elapsed_raw),
            model=str(item.get("model", "")),
            notes=str(item.get("notes", "")),
        ))
    return records


def score_runs(records: list[D4RunRecord]) -> dict:
    """Compute summary counts, pass rate, mean score, and gate."""
    total = len(records)
    passed = sum(1 for r in records if r.status == "passed")
    failed = sum(1 for r in records if r.status == "failed")
    errors = sum(1 for r in records if r.status == "error")
    waived = sum(1 for r in records if r.status == "waived")
    active = [r for r in records if r.status != "waived"]
    denom = len(active)
    pass_rate = (passed / denom) if denom else 0.0
    mean_score = (sum(r.score for r in active) / denom) if denom else 0.0
    gate = denom > 0 and errors == 0
    return {
        "total": total,
        "active": denom,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "waived": waived,
        "pass_rate": pass_rate,
        "mean_score": mean_score,
        "gate": gate,
    }


def render_markdown(records: list[D4RunRecord], summary: dict) -> str:
    """Render a deterministic Markdown summary of D4 runs."""
    lines = [
        "# D4 Baseline Summary", "",
        "| task_id | status | score | elapsed_s | model |",
        "|---|---|---|---|---|",
    ]
    for r in records:
        lines.append(
            f"| {r.task_id} | {r.status} | {r.score:.2f} "
            f"| {r.elapsed_s:.2f} | {r.model or '-'} |"
        )
    lines += [
        "",
        f"Total={summary['total']} Active={summary['active']} "
        f"Passed={summary['passed']} Failed={summary['failed']} "
        f"Errors={summary['errors']} Waived={summary['waived']}",
        f"pass_rate={summary['pass_rate']:.3f} mean_score={summary['mean_score']:.3f}",
        f"GATE: {'PASS' if summary['gate'] else 'FAIL'}",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)

    records = load_runs(args.runs)
    summary = score_runs(records)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "d4_summary.json").write_text(
        json.dumps(
            {"summary": summary, "records": [r.__dict__ for r in records]},
            indent=2,
        ),
        encoding="utf-8",
    )
    md = render_markdown(records, summary)
    (args.out / "d4_summary.md").write_text(md, encoding="utf-8")
    print(md)
    return 0 if summary["gate"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

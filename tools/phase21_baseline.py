"""Phase 21 baseline comparison: multi-step construct vs. single-shot generate.

Runs a set of tasks from ``evals/tasks`` (or a deterministic dry-run stub)
through both ``construct_part`` and ``generate_part``, scores both against
``judge_task`` / ``score_task``, and writes JSON + Markdown summary reports.
"""

from __future__ import annotations

import argparse
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.construct import construct_part
from aturb.agent.generate import DEFAULT_PART_ID, generate_part
from aturb.agent.generate_cli import write_generate_manifest
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.config import load_config, timeout_s
from aturb.contract.types import BuildRequest, BuildResult
from aturb.evals.answer import load_answer
from aturb.evals.judge import PROJECT_DIR_NAME, judge_task
from aturb.evals.task import load_task
from aturb.packs import discover, load_runner

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TASKS_ROOT = REPO_ROOT / "evals" / "tasks"
DEFAULT_PACKS_ROOT = REPO_ROOT / "packs"

_STUB_PART_SOURCE = '''"""Stub part for dry-run Phase 21 baseline."""
# --- PARAMS ---
LENGTH_MM = 100.0
WIDTH_MM = 50.0
THICKNESS_MM = 6.0
# --- END PARAMS ---

def build(doc):
    return None
'''


@dataclass(frozen=True)
class ModeOutcome:
    mode: str
    task_id: str
    status: str
    score: float
    passed: bool
    elapsed_s: float
    error: str = ""


class _DryClient:
    """Deterministic offline model client for --dry-run."""

    def complete(self, request: ModelRequest) -> ModelResponse:
        if "plan" in request.system.lower() or "steps" in request.user.lower():
            text = (
                "STEP 1 | base | Create base plate | verify_focus: bbox\n"
                "DONE"
            )
            return ModelResponse(text=text, input_tokens=40, output_tokens=20)
        return ModelResponse(
            text=_STUB_PART_SOURCE, input_tokens=60, output_tokens=40,
        )


class _DryRunner:
    """Offline runner that copies the task seed STEP if present, else fails cleanly."""

    def __init__(self, tasks_root: Path) -> None:
        self._tasks_root = tasks_root

    def build(self, request: BuildRequest) -> BuildResult:
        out_dir = Path(request.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        step_out = out_dir / f"{request.part_id}.step"
        seed_step = self._tasks_root / request.part_id / "seed.step"
        if seed_step.is_file():
            shutil.copy2(seed_step, step_out)
            return BuildResult(
                status="ok", failure_kind=None, error_text="",
                artifacts={"step": str(step_out)},
            )
        return BuildResult(
            status="failed", failure_kind="dry_run_no_cad",
            error_text="dry-run runner has no CAD backend", artifacts={},
        )


def _select_task_dirs(tasks_root: Path, names: list[str], limit: int | None) -> list[Path]:
    if names:
        dirs = [tasks_root / name for name in names]
        missing = [str(d) for d in dirs if not d.is_dir()]
        if missing:
            raise ValueError(f"task directory not found: {', '.join(missing)}")
    else:
        dirs = sorted(p for p in tasks_root.iterdir() if p.is_dir())
    return dirs[:limit] if limit is not None else dirs


def _run_generate_mode(
    task_dir: Path, work_dir: Path, client, runner, settings: dict,
    pack, seconds: int,
) -> ModeOutcome:
    started = time.perf_counter()
    spec = load_task(task_dir)
    answer = load_answer(task_dir)
    part_id = answer.part_id or DEFAULT_PART_ID
    ws = work_dir / "generate" / spec.task_id
    try:
        gen = generate_part(
            spec.prompt, ws, client, runner, settings, pack,
            timeout_s=seconds, part_id=part_id,
        )
        write_generate_manifest(gen)
        eval_dir = work_dir / "eval_gen" / spec.task_id
        shutil.copytree(task_dir, eval_dir)
        project_dir = eval_dir / PROJECT_DIR_NAME
        project_dir.mkdir(parents=True, exist_ok=True)
        for src in ws.iterdir():
            if src.is_file() and src.suffix == ".py":
                shutil.copy2(src, project_dir / src.name)
        judgement = judge_task(eval_dir, runner, seconds)
        res = judgement.result
        return ModeOutcome(
            mode="generate", task_id=spec.task_id, status=res.status,
            score=float(res.score), passed=res.status == "passed",
            elapsed_s=time.perf_counter() - started, error=res.error_text or "",
        )
    except Exception as exc:
        return ModeOutcome(
            mode="generate", task_id=spec.task_id, status="error",
            score=0.0, passed=False, elapsed_s=time.perf_counter() - started,
            error=str(exc)[:300],
        )


def _run_construct_mode(
    task_dir: Path, work_dir: Path, client, runner, settings: dict,
    pack, seconds: int,
) -> ModeOutcome:
    started = time.perf_counter()
    spec = load_task(task_dir)
    answer = load_answer(task_dir)
    part_id = answer.part_id or DEFAULT_PART_ID
    ws = work_dir / "construct" / spec.task_id
    try:
        res = construct_part(
            spec.prompt, part_id, ws, client, runner, settings, pack,
            timeout_s=seconds, render_views=False,
        )
        return ModeOutcome(
            mode="construct", task_id=spec.task_id,
            status="passed" if res.passed else "failed",
            score=1.0 if res.passed else 0.0, passed=bool(res.passed),
            elapsed_s=time.perf_counter() - started,
            error=(res.stop_reason or "")[:300],
        )
    except Exception as exc:
        return ModeOutcome(
            mode="construct", task_id=spec.task_id, status="error",
            score=0.0, passed=False, elapsed_s=time.perf_counter() - started,
            error=str(exc)[:300],
        )


def summarize(outcomes: list[ModeOutcome]) -> dict:
    """Compute per-mode pass rate and mean score."""
    summary: dict[str, dict] = {}
    for mode in ("construct", "generate"):
        items = [o for o in outcomes if o.mode == mode]
        n = len(items)
        passed = sum(1 for o in items if o.passed)
        mean_score = (sum(o.score for o in items) / n) if n else 0.0
        summary[mode] = {
            "count": n, "passed": passed,
            "pass_rate": (passed / n) if n else 0.0,
            "mean_score": mean_score,
        }
    return summary


def _render_markdown(outcomes: list[ModeOutcome], summary: dict) -> str:
    lines = [
        "# Phase 21 Baseline: construct vs. generate", "",
        "| task_id | mode | status | score | elapsed_s |",
        "|---|---|---|---|---|",
    ]
    for o in outcomes:
        lines.append(
            f"| {o.task_id} | {o.mode} | {o.status} "
            f"| {o.score:.2f} | {o.elapsed_s:.2f} |"
        )
    lines += ["", "## Summary", ""]
    for mode, stats in summary.items():
        lines.append(
            f"- {mode}: {stats['passed']}/{stats['count']} passed "
            f"(rate={stats['pass_rate']:.2f}, mean_score={stats['mean_score']:.2f})"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--tasks-root", type=Path, default=DEFAULT_TASKS_ROOT)
    parser.add_argument("--packs-root", type=Path, default=DEFAULT_PACKS_ROOT)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--task", action="append",
                        default=[], metavar="TASK_ID")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    task_dirs = _select_task_dirs(args.tasks_root, args.task, args.limit)
    args.out.mkdir(parents=True, exist_ok=True)

    if args.dry_run:
        client = _DryClient()
        runner = _DryRunner(args.tasks_root)
        settings = agent_settings({"agent": {"model": "dry-run"}})
        manifests = discover(args.packs_root)
        pack = manifests.get("freecad") or next(iter(manifests.values()))
        seconds = 30
    else:
        from aturb.agent.model import client_from_config
        from aturb.config import active_pack
        cfg = load_config(args.config)
        settings = agent_settings(cfg)
        name = active_pack(cfg)
        manifests = discover(args.packs_root)
        pack = manifests[name]
        runner = load_runner(name, cfg, args.packs_root)
        client = client_from_config(cfg)
        seconds = timeout_s(cfg)

    outcomes: list[ModeOutcome] = []
    for task_dir in task_dirs:
        work_dir = args.out / "work"
        outcomes.append(_run_construct_mode(
            task_dir, work_dir, client, runner, settings, pack, seconds,
        ))
        outcomes.append(_run_generate_mode(
            task_dir, work_dir, client, runner, settings, pack, seconds,
        ))

    summary = summarize(outcomes)
    (args.out / "phase21_baseline.json").write_text(
        json.dumps({"summary": summary, "outcomes": [
                   o.__dict__ for o in outcomes]}, indent=2),
        encoding="utf-8",
    )
    (args.out / "phase21_baseline.md").write_text(
        _render_markdown(outcomes, summary), encoding="utf-8",
    )
    print(_render_markdown(outcomes, summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

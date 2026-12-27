"""Tests for Phase 21 baseline comparison harness (P24-14)."""

from __future__ import annotations

import json
from pathlib import Path

from tools.phase21_baseline import ModeOutcome, main, summarize

REPO_ROOT = Path(__file__).resolve().parents[1]
TASKS_ROOT = REPO_ROOT / "evals" / "tasks"


def test_summarize_computes_per_mode_rates():
    outcomes = [
        ModeOutcome("construct", "t1", "passed", 1.0, True, 0.5),
        ModeOutcome("construct", "t2", "failed", 0.0, False, 0.5),
        ModeOutcome("generate", "t1", "passed", 1.0, True, 0.4),
        ModeOutcome("generate", "t2", "passed", 1.0, True, 0.4),
    ]
    summary = summarize(outcomes)
    assert summary["construct"]["pass_rate"] == 0.5
    assert summary["generate"]["pass_rate"] == 1.0


def test_phase21_baseline_dry_run_writes_reports(tmp_path: Path):
    out_dir = tmp_path / "out"
    code = main([
        "--out", str(out_dir),
        "--tasks-root", str(TASKS_ROOT),
        "--limit", "1",
        "--dry-run",
    ])
    assert code == 0
    payload = json.loads(
        (out_dir / "phase21_baseline.json").read_text(encoding="utf-8"))
    assert payload["summary"]["construct"]["count"] == 1
    assert payload["summary"]["generate"]["count"] == 1
    assert (out_dir / "phase21_baseline.md").is_file()

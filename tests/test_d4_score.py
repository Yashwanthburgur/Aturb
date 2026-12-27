"""Tests for D4 baseline scoring tool (P24-18)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.d4_score import D4RunRecord, load_runs, main, score_runs


def test_score_runs_excludes_waived_and_gates_errors():
    records = [
        D4RunRecord("t1", "passed", 1.0, 2.0, "d4"),
        D4RunRecord("t2", "failed", 0.0, 3.0, "d4"),
        D4RunRecord("t3", "waived", 0.0, 0.0, "d4", "endpoint offline"),
    ]
    summary = score_runs(records)
    assert summary["total"] == 3
    assert summary["active"] == 2
    assert summary["waived"] == 1
    assert summary["pass_rate"] == 0.5
    assert summary["mean_score"] == 0.5
    assert summary["gate"] is True

    with_err = records + [D4RunRecord("t4", "error", 0.0, 1.0, "d4")]
    assert score_runs(with_err)["gate"] is False
    assert score_runs([D4RunRecord("t3", "waived", 0.0)])["gate"] is False


def test_load_runs_and_cli_round_trip(tmp_path: Path):
    runs_file = tmp_path / "runs.jsonl"
    runs_file.write_text(
        '\n'
        '{"task_id": "plate_2holes", "status": "passed", "score": 1.0, "elapsed_s": 4.2}\n'
        '{"task_id": "l_bracket", "status": "failed", "score": 0.0, "elapsed_s": 5.1}\n',
        encoding="utf-8",
    )
    records = load_runs(runs_file)
    assert len(records) == 2

    out_dir = tmp_path / "out"
    code = main(["--runs", str(runs_file), "--out", str(out_dir)])
    assert code == 0
    payload = json.loads(
        (out_dir / "d4_summary.json").read_text(encoding="utf-8"))
    assert payload["summary"]["pass_rate"] == 0.5
    assert (out_dir / "d4_summary.md").is_file()


@pytest.mark.parametrize("bad_line", [
    '{"status": "passed", "score": 1.0}',
    '{"task_id": "t1", "status": "bogus", "score": 1.0}',
    '{"task_id": "t1", "status": "passed", "score": true}',
])
def test_load_runs_rejects_invalid_records(tmp_path: Path, bad_line: str):
    runs_file = tmp_path / "bad.jsonl"
    runs_file.write_text(bad_line + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_runs(runs_file)

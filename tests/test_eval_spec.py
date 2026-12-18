"""Tests for the Phase 23 drawing benchmark harness and its scoring."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image

from tools.eval_spec import main
from tools.spec_cases import CASES, build_case

ROOT = Path(__file__).resolve().parents[1]


def test_png_generation_for_every_case(tmp_path):
    for case in CASES:
        path = build_case(case, tmp_path / case.case_id)
        assert path.is_file() and path.stat().st_size > 0
        with Image.open(path) as image:
            assert image.size == case.size
    oversized = next(c for c in CASES if c.oversized)
    assert oversized.size == (2400, 1800)


def test_dry_run_cli_exits_zero_and_writes_reports(tmp_path):
    out = tmp_path / "eval"
    result = subprocess.run(
        [sys.executable, "tools/eval_spec.py", "--out", str(out), "--dry-run"],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr
    assert "[5/5] oversized_tiled_plate" in result.stdout
    assert (out / "spec_eval_report.md").is_file()
    payload = json.loads((out / "spec_eval_results.json").read_text())
    assert len(payload["results"]) == len(CASES)
    assert all(item["passed"] for item in payload["results"])
    assert (out / "oversized_tiled_plate" / "drawing.png").is_file()


def test_case_filtering(tmp_path):
    out = tmp_path / "selected"
    result = subprocess.run(
        [sys.executable, "tools/eval_spec.py", "--out", str(out), "--dry-run",
         "--case", "clean_plate_mm,imperial_plate_in"],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr
    payload = json.loads((out / "spec_eval_results.json").read_text())
    assert [item["case_id"] for item in payload["results"]] == [
        "clean_plate_mm", "imperial_plate_in"]


def test_per_case_error_isolation_and_redaction(tmp_path, monkeypatch, capsys):
    import tools.eval_spec as harness
    original = harness._run_case

    def flaky(case, *args):
        if case.case_id == "clean_plate_mm":
            raise TimeoutError("network timeout api_key=SYNTHETIC_SECRET")
        return original(case, *args)

    monkeypatch.setattr(harness, "_run_case", flaky)
    out = tmp_path / "resilient"
    assert main(["--out", str(out), "--dry-run", "--case",
                 "clean_plate_mm,imperial_plate_in"]) == 1
    payload = json.loads((out / "spec_eval_results.json").read_text())
    assert payload["results"][0]["status"] == "error"
    assert payload["results"][1]["status"] == "ok"
    assert "SYNTHETIC_SECRET" not in json.dumps(payload)
    assert "[2/2] imperial_plate_in" in capsys.readouterr().out


def test_missing_projection_case_detects_open_unknown(tmp_path):
    out = tmp_path / "eval"
    result = subprocess.run(
        [sys.executable, "tools/eval_spec.py", "--out", str(out), "--dry-run",
         "--case", "u_channel_missing_proj"],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr
    payload = json.loads((out / "spec_eval_results.json").read_text())
    case = payload["results"][0]
    assert case["projection"] == "unknown"
    assert case["unknowns"] >= 1
    assert case["checks"]["unknown_projection_detected"] is True
    assert case["passed"] is True

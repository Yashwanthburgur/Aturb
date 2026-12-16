"""Tests for the planted-error benchmark harness and its scoring."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from aturb.verify.render import contact_sheet, render_views
from tools.critic_cases import CASES, build_case
from tools.eval_critic import CaseResult, _gate, _score, main

ROOT = Path(__file__).resolve().parents[1]


def _result(case_id, kind, planted, flagged, high):
    return CaseResult(case_id=case_id, kind=kind, planted_severity=planted,
                      status="ok", flagged=flagged, high_severity_flagged=high,
                      findings=[], error="")


def test_perfect_score_passes_gate():
    results = [
        _result("clean_plate_holes", "clean", "", False, False),
        _result("clean_u_channel_40mm_ends", "clean", "", False, False),
        _result("clean_l_bracket_fillet", "clean", "", False, False),
        _result("err_u_channel_wrong_axis", "planted", "high", True, True),
        _result("err_u_channel_flanges_down", "planted", "high", True, True),
        _result("err_holes_wrong_face", "planted", "high", True, True),
        _result("err_missing_holes", "planted", "high", True, True),
        _result("err_missing_fillets", "planted", "medium", True, False),
    ]
    score = _score(results)
    assert score["tp"] == 5 and score["fn"] == 0
    assert score["fp"] == 0 and score["tn"] == 3
    assert score["recall"] == 1.0
    assert score["high_severity_precision"] == 1.0
    assert score["false_positive_rate"] == 0.0
    assert _gate(score) is True


def test_noisy_false_positive_client_fails_gate():
    results = [
        _result("clean_plate_holes", "clean", "", False, True),
        _result("clean_u_channel_40mm_ends", "clean", "", False, False),
        _result("clean_l_bracket_fillet", "clean", "", False, False),
        _result("err_u_channel_wrong_axis", "planted", "high", True, True),
        _result("err_u_channel_flanges_down", "planted", "high", False, False),
        _result("err_holes_wrong_face", "planted", "high", True, True),
        _result("err_missing_holes", "planted", "high", True, True),
        _result("err_missing_fillets", "planted", "medium", False, False),
    ]
    score = _score(results)
    assert score["fp"] == 1
    assert score["recall"] < 0.75
    assert _gate(score) is False


def test_build_and_render_cases(tmp_path):
    planted = [c for c in CASES if c.kind == "planted"][:2]
    clean = next(c for c in CASES if c.kind == "clean")
    for case in (*planted, clean):
        step = build_case(case, tmp_path / case.case_id)
        assert step.is_file() and step.stat().st_size > 0
        views = render_views(step, tmp_path / case.case_id / "renders")
        assert set(views) == {"iso", "front", "top", "right"}
        sheet = contact_sheet(views, tmp_path / case.case_id / "sheet.png")
        assert sheet.is_file() and sheet.stat().st_size > 0


def test_case_filtering_and_error_resilience(tmp_path, monkeypatch, capsys):
    selected = tmp_path / "selected"
    completed = subprocess.run(
        [sys.executable, "tools/eval_critic.py", "--out", str(selected), "--dry-run",
         "--case", "clean_plate_holes,err_missing_holes"],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert completed.returncode == 0, completed.stderr
    assert "[1/2] clean_plate_holes" in completed.stdout
    payload = json.loads((selected / "critic_eval_results.json").read_text())
    assert [item["case_id"] for item in payload["results"]] == [
        "clean_plate_holes", "err_missing_holes"]
    assert "raw_reply" in payload["results"][0]

    import tools.eval_critic as harness
    original = harness._run_case

    def flaky(case, *args):
        if case.case_id == "clean_plate_holes":
            raise TimeoutError("network timeout api_key=SYNTHETIC_SECRET")
        return original(case, *args)

    monkeypatch.setattr(harness, "_run_case", flaky)
    resilient = tmp_path / "resilient"
    assert main(["--out", str(resilient), "--dry-run", "--case",
                 "clean_plate_holes,err_missing_holes"]) == 0
    payload = json.loads((resilient / "critic_eval_results.json").read_text())
    assert payload["results"][0]["status"] == "error"
    assert payload["results"][1]["status"] == "ok"
    assert "SYNTHETIC_SECRET" not in json.dumps(payload)
    assert "[2/2] err_missing_holes" in capsys.readouterr().out


def test_dry_run_cli_exits_zero(tmp_path):
    out = tmp_path / "eval"
    result = subprocess.run(
        [sys.executable, "tools/eval_critic.py",
            "--out", str(out), "--dry-run"],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr
    assert "GATE: PASS" in result.stdout
    assert (out / "critic_eval_report.md").is_file()
    payload = json.loads((out / "critic_eval_results.json").read_text())
    assert payload["gate"] is True
    assert len(payload["results"]) == len(CASES)

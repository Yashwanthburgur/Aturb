"""Tests for the ADR-0025 clean-control visual critic benchmark (P24-08)."""

from __future__ import annotations

import json
from pathlib import Path

from aturb.verify.step import load_step
from tools.critic_controls import (
    CLEAN_CONTROLS,
    FP_RATE_MAX,
    MIN_CLEAN_CONTROLS,
    ControlResult,
    build_control_case,
    main,
    score_controls,
)


def test_clean_controls_catalog_meets_adr_0025_size() -> None:
    assert len(CLEAN_CONTROLS) >= MIN_CLEAN_CONTROLS == 30
    ids = [case.case_id for case in CLEAN_CONTROLS]
    assert len(set(ids)) == len(ids)
    assert all(case.kind == "clean" and case.requirement.strip()
               for case in CLEAN_CONTROLS)


def test_score_controls_enforces_fp_rate_and_sample_size() -> None:
    clean_30 = [ControlResult(f"c{i}", "ok", False, [], "") for i in range(30)]
    s0 = score_controls(clean_30)
    assert s0["gate"] is True and s0["false_positive_rate"] == 0.0

    one_fp = [ControlResult(
        "c0", "ok", True, [{"severity": "high"}], "")] + clean_30[1:]
    s1 = score_controls(one_fp)
    assert s1["false_positive_rate"] <= FP_RATE_MAX
    assert s1["gate"] is True

    two_fp = (
        [ControlResult(f"c{i}", "ok", True, [{"severity": "high"}], "")
         for i in range(2)]
        + clean_30[2:]
    )
    s2 = score_controls(two_fp)
    assert s2["false_positive_rate"] > FP_RATE_MAX
    assert s2["gate"] is False

    small = score_controls(clean_30[:5])
    assert small["fp_gate"] is True
    assert small["sample_gate"] is False
    assert small["gate"] is False


def test_all_30_clean_control_shapes_export_valid_single_solids(tmp_path: Path) -> None:
    for case in CLEAN_CONTROLS:
        step_path = build_control_case(case, tmp_path / case.case_id)
        model = load_step(step_path)
        assert model.is_valid and model.is_single_solid, f"{case.case_id} invalid"


def test_dry_run_subset_writes_report_and_json(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    code = main(["--out", str(out_dir), "--dry-run", "--limit", "2"])
    assert code == 1  # sample_gate requires 30 controls
    data = json.loads(
        (out_dir / "critic_controls_results.json").read_text(encoding="utf-8"))
    assert data["score"]["total"] == 2
    assert data["score"]["fp"] == 0
    assert data["score"]["fp_gate"] is True
    assert data["score"]["sample_gate"] is False
    assert (out_dir / "critic_controls_report.md").is_file()

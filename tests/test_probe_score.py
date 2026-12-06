"""Tests for the probe scoring tool."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from probe_score import TOLERANCE_MM, main  # noqa: E402

# The exact keys and value shapes written by write_generate_manifest.
MANIFEST_WITH_GEOMETRY = """\
status = "ok"
part_id = "part0001"
stop_reason = "done"
attempts = 1
input_tokens = 100
output_tokens = 50
cost_usd = 0.0
prompt_version = "v1"
build_status = "ok"
failure_kind = ""
error = ""
conventions = []
part_file = "part.py"
step_file = "part.step"
native_file = "part.FCStd"
is_valid = true
is_single_solid = true
volume = 35214.602
bbox_size = [120.0, 60.0, 5.0]
hole_count = 2
holes = [{ diameter = 10.0, x = -40.0, y = 0.0 }, { diameter = 10.0, x = 40.0, y = 0.0 }]
"""

MANIFEST_WITHOUT_GEOMETRY = """\
status = "error"
part_id = "part0001"
stop_reason = "build_failed"
attempts = 2
input_tokens = 100
output_tokens = 50
cost_usd = 0.0
prompt_version = "v1"
build_status = "failed"
failure_kind = "runner_crash"
error = "boom"
conventions = []
part_file = ""
step_file = ""
native_file = ""
"""

FULL_TRUTH = """\
is_valid = true
is_single_solid = true
bbox_size = [120.0, 60.0, 5.0]
hole_count = 2
hole_diameters = [10.0, 10.0]
"""


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _workspace(tmp_path: Path, manifest: str) -> Path:
    workspace = tmp_path / "workspace"
    _write(workspace / "result.toml", manifest)
    return workspace


def _truth(tmp_path: Path, text: str) -> Path:
    return _write(tmp_path / "truth.toml", text)


def test_full_pass_with_real_manifest_keys(tmp_path, capsys):
    workspace = _workspace(tmp_path, MANIFEST_WITH_GEOMETRY)
    truth = _truth(tmp_path, FULL_TRUTH)

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS is_valid" in out
    assert "PASS is_single_solid" in out
    assert "PASS bbox_size" in out
    assert "PASS hole_count" in out
    assert "PASS hole_diameters" in out
    assert "passed 5 of 5" in out


def test_tolerance_boundary_passes_at_limit(tmp_path, capsys):
    manifest = MANIFEST_WITH_GEOMETRY.replace(
        "bbox_size = [120.0, 60.0, 5.0]",
        f"bbox_size = [{120.0 + TOLERANCE_MM}, 60.0, 5.0]",
    )
    workspace = _workspace(tmp_path, manifest)
    truth = _truth(tmp_path, "bbox_size = [120.0, 60.0, 5.0]\n")

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS bbox_size" in out


def test_tolerance_boundary_fails_beyond_limit(tmp_path, capsys):
    manifest = MANIFEST_WITH_GEOMETRY.replace(
        "bbox_size = [120.0, 60.0, 5.0]",
        f"bbox_size = [{120.0 + TOLERANCE_MM + 0.001}, 60.0, 5.0]",
    )
    workspace = _workspace(tmp_path, manifest)
    truth = _truth(tmp_path, "bbox_size = [120.0, 60.0, 5.0]\n")

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 1
    assert "FAIL bbox_size" in out
    assert "passed 0 of 1" in out


def test_hole_diameter_tolerance_boundary(tmp_path, capsys):
    manifest = MANIFEST_WITH_GEOMETRY.replace(
        "{ diameter = 10.0, x = -40.0, y = 0.0 }",
        f"{{ diameter = {10.0 + TOLERANCE_MM}, x = -40.0, y = 0.0 }}",
    )
    workspace = _workspace(tmp_path, manifest)
    truth = _truth(tmp_path, "hole_diameters = [10.0, 10.0]\n")

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS hole_diameters" in out


def test_failing_geometry_values(tmp_path, capsys):
    manifest = (
        MANIFEST_WITH_GEOMETRY
        .replace("is_valid = true", "is_valid = false")
        .replace("bbox_size = [120.0, 60.0, 5.0]", "bbox_size = [120.0, 60.0, 6.0]")
        .replace("hole_count = 2", "hole_count = 3")
    )
    workspace = _workspace(tmp_path, manifest)
    truth = _truth(tmp_path, FULL_TRUTH)

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 1
    assert "FAIL is_valid" in out
    assert "FAIL bbox_size" in out
    assert "FAIL hole_count" in out
    assert "PASS is_single_solid" in out
    assert "passed 2 of 5" in out


def test_missing_geometry_failed_build_does_not_crash(tmp_path, capsys):
    workspace = _workspace(tmp_path, MANIFEST_WITHOUT_GEOMETRY)
    truth = _truth(tmp_path, FULL_TRUTH)

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 1
    for name in ("is_valid", "is_single_solid", "bbox_size", "hole_count",
                 "hole_diameters"):
        assert f"FAIL {name} (missing geometry)" in out
    assert "passed 0 of 5" in out


def test_partial_truth_file_runs_only_specified_checks(tmp_path, capsys):
    workspace = _workspace(tmp_path, MANIFEST_WITH_GEOMETRY)
    truth = _truth(tmp_path, "hole_count = 2\n")

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS hole_count" in out
    assert "is_valid" not in out
    assert "passed 1 of 1" in out


def test_bbox_order_sorted_compares_sorted(tmp_path, capsys):
    manifest = MANIFEST_WITH_GEOMETRY.replace(
        "bbox_size = [120.0, 60.0, 5.0]", "bbox_size = [5.0, 120.0, 60.0]")
    workspace = _workspace(tmp_path, manifest)
    truth = _truth(
        tmp_path, 'bbox_size = [120.0, 60.0, 5.0]\nbbox_order = "sorted"\n')

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS bbox_size" in out


def test_bbox_order_default_is_ordered(tmp_path, capsys):
    manifest = MANIFEST_WITH_GEOMETRY.replace(
        "bbox_size = [120.0, 60.0, 5.0]", "bbox_size = [5.0, 120.0, 60.0]")
    workspace = _workspace(tmp_path, manifest)
    truth = _truth(tmp_path, "bbox_size = [120.0, 60.0, 5.0]\n")

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 1
    assert "FAIL bbox_size" in out


def test_missing_workspace_exits_2(tmp_path, capsys):
    truth = _truth(tmp_path, FULL_TRUTH)

    code = main([str(tmp_path / "nope"), str(truth)])

    assert code == 2
    assert "workspace not found" in capsys.readouterr().err


def test_missing_result_toml_exits_2(tmp_path, capsys):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    truth = _truth(tmp_path, FULL_TRUTH)

    code = main([str(workspace), str(truth)])

    assert code == 2
    assert "result.toml not found" in capsys.readouterr().err


def test_missing_truth_file_exits_2(tmp_path, capsys):
    workspace = _workspace(tmp_path, MANIFEST_WITH_GEOMETRY)

    code = main([str(workspace), str(tmp_path / "nope.toml")])

    assert code == 2
    assert "truth file not found" in capsys.readouterr().err


def test_wrong_arg_count_exits_2(tmp_path, capsys):
    assert main([]) == 2
    assert main([str(tmp_path)]) == 2
    assert main([str(tmp_path), "a", "b"]) == 2


def test_truth_with_no_known_checks_exits_2(tmp_path, capsys):
    workspace = _workspace(tmp_path, MANIFEST_WITH_GEOMETRY)
    truth = _truth(tmp_path, "unrelated_key = 1\n")

    code = main([str(workspace), str(truth)])

    assert code == 2
    assert "no known checks" in capsys.readouterr().err


def test_hole_diameters_sorted_before_compare(tmp_path, capsys):
    manifest = MANIFEST_WITH_GEOMETRY.replace(
        "holes = [{ diameter = 10.0, x = -40.0, y = 0.0 }, { diameter = 10.0, x = 40.0, y = 0.0 }]",
        "holes = [{ diameter = 12.0, x = -40.0, y = 0.0 }, { diameter = 8.0, x = 40.0, y = 0.0 }]",
    )
    workspace = _workspace(tmp_path, manifest)
    truth = _truth(tmp_path, "hole_diameters = [12.0, 8.0]\n")

    code = main([str(workspace), str(truth)])

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS hole_diameters" in out


@pytest.mark.parametrize("bad_truth", ["bbox_order = \"diagonal\"\n"])
def test_invalid_bbox_order_exits_2(tmp_path, capsys, bad_truth):
    workspace = _workspace(tmp_path, MANIFEST_WITH_GEOMETRY)
    truth = _truth(tmp_path, "bbox_size = [120.0, 60.0, 5.0]\n" + bad_truth)

    code = main([str(workspace), str(truth)])

    assert code == 2
    assert "bbox_order" in capsys.readouterr().err

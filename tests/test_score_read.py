"""Tests for the vision-reply scoring spike."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "tools" / "spikes"))

from score_read import TOLERANCE, main  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _run(tmp_path: Path, reply: str, truth: str):
    reply_path = _write(tmp_path / "reply.txt", reply)
    truth_path = _write(tmp_path / "truth.toml", truth)
    return main([str(reply_path), str(truth_path)])


def test_exact_match_passes(tmp_path, capsys):
    code = _run(tmp_path, "length = 120\nwidth = 60\n",
                "length = 120.0\nwidth = 60.0\n")

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS length" in out
    assert "PASS width" in out
    assert "correct 2 of 2" in out


def test_tolerance_edge_passes_at_limit(tmp_path, capsys):
    reply = f"length = {120.0 + TOLERANCE}\n"
    code = _run(tmp_path, reply, "length = 120.0\n")

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS length" in out


def test_tolerance_edge_fails_beyond_limit(tmp_path, capsys):
    reply = f"length = {120.0 + TOLERANCE + 0.001}\n"
    code = _run(tmp_path, reply, "length = 120.0\n")

    out = capsys.readouterr().out
    assert code == 1
    assert "WRONG length" in out
    assert "correct 0 of 1" in out


def test_wrong_value_reports_wrong(tmp_path, capsys):
    code = _run(tmp_path, "length = 999\n", "length = 120.0\n")

    out = capsys.readouterr().out
    assert code == 1
    assert "WRONG length" in out
    assert "correct 0 of 1" in out


def test_missing_id_reports_missing(tmp_path, capsys):
    code = _run(tmp_path, "length = 120\n", "length = 120.0\nwidth = 60.0\n")

    out = capsys.readouterr().out
    assert code == 1
    assert "PASS length" in out
    assert "MISSING width" in out
    assert "correct 1 of 2" in out


def test_noisy_prose_lines_are_ignored(tmp_path, capsys):
    reply = (
        "Here are the dimensions I can read:\n"
        "length = 120 mm\n"
        "width = 60.0 millimetres\n"
        "I cannot tell the height.\n"
    )
    code = _run(tmp_path, reply, "length = 120.0\nwidth = 60.0\n")

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS length" in out
    assert "PASS width" in out
    assert "correct 2 of 2" in out


def test_units_and_whitespace_after_number_are_tolerated(tmp_path, capsys):
    code = _run(tmp_path, "length=120.5   mm\n", "length = 120.5\n")

    out = capsys.readouterr().out
    assert code == 0
    assert "PASS length" in out


def test_missing_reply_file_exits_2(tmp_path, capsys):
    truth_path = _write(tmp_path / "truth.toml", "length = 120.0\n")

    code = main([str(tmp_path / "nope.txt"), str(truth_path)])

    assert code == 2
    assert "reply file not found" in capsys.readouterr().err


def test_missing_truth_file_exits_2(tmp_path, capsys):
    reply_path = _write(tmp_path / "reply.txt", "length = 120\n")

    code = main([str(reply_path), str(tmp_path / "nope.toml")])

    assert code == 2
    assert "truth file not found" in capsys.readouterr().err


def test_wrong_arg_count_exits_2(tmp_path, capsys):
    assert main([]) == 2
    assert main([str(tmp_path / "a")]) == 2
    assert main([str(tmp_path / "a"), str(tmp_path / "b"),
                str(tmp_path / "c")]) == 2


def test_unreadable_truth_exits_2(tmp_path, capsys):
    reply_path = _write(tmp_path / "reply.txt", "length = 120\n")
    truth_path = _write(tmp_path / "truth.toml", "length = \"not a number\"\n")

    code = main([str(reply_path), str(truth_path)])

    assert code == 2
    assert "cannot read" in capsys.readouterr().err


def test_cli_subprocess_scores_reply(tmp_path):
    reply_path = _write(tmp_path / "reply.txt", "length = 120\nwidth = 60\n")
    truth_path = _write(tmp_path / "truth.toml", "length = 120.0\nwidth = 60.0\n")
    script = Path(__file__).resolve().parents[1] / "tools" / "spikes" / "score_read.py"

    result = subprocess.run(
        [sys.executable, str(script), str(reply_path), str(truth_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "correct 2 of 2" in result.stdout


def test_cli_subprocess_missing_args_exits_2():
    script = Path(__file__).resolve().parents[1] / "tools" / "spikes" / "score_read.py"

    result = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2

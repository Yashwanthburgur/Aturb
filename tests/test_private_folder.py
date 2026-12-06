"""Guards for the confidential evals/private/ folder.

The folder holds customer material that must never be committed. These
tests prove that git tracks nothing under it and that .gitignore actively
ignores paths inside it. They skip cleanly when git is unavailable.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

git = shutil.which("git")
pytestmark = pytest.mark.skipif(
    git is None, reason="git is not available on this machine")


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [git, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_no_tracked_files_under_evals_private():
    """git ls-files evals/private must print nothing."""
    result = _git("ls-files", "evals/private")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", (
        f"tracked files under evals/private: {result.stdout!r}"
    )


def test_gitignore_ignores_paths_inside_evals_private():
    """git check-ignore must report a dummy path inside evals/private as ignored."""
    result = _git("check-ignore", "-q",
                  "evals/private/dummy_customer_file.txt")
    assert result.returncode == 0, (
        "evals/private/dummy_customer_file.txt is not ignored by .gitignore"
    )

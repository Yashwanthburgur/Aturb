"""Build and score the private DK oracle without exposing private values."""

from __future__ import annotations

import io
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from aturb.agent.seed import seed_workspace
from aturb.config import active_pack, load_config, timeout_s
from aturb.packs import default_packs_root, discover, load_runner

REPO_ROOT = Path(__file__).resolve().parents[1]
ORACLE = REPO_ROOT / "evals/private/dk_bracket/oracle/dks0001_saddle_bracket.py"
TRUTH = REPO_ROOT / "evals/private/dk_bracket/truth.toml"
CONFIG = REPO_ROOT / "aturb.local.toml"
sys.path.insert(0, str(REPO_ROOT / "tools"))

from probe_score import main as probe_score_main  # noqa: E402


def _safe_score_output(text: str) -> str:
    """Keep only check names, verdicts and aggregate pass counts."""
    safe = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("PASS ", "FAIL ")):
            fields = stripped.split()
            if len(fields) >= 2:
                safe.append(f"{fields[0]} {fields[1]}")
        elif re.fullmatch(r"passed \d+ of \d+", stripped):
            safe.append(stripped)
    return "\n".join(safe) or "no score summary produced"


@pytest.mark.freecad
def test_private_dk_oracle(tmp_path):
    required = (ORACLE, TRUTH, CONFIG)
    if not all(path.is_file() for path in required):
        pytest.skip("private DK bracket eval material not present")

    cfg = load_config(CONFIG)
    pack_name = active_pack(cfg)
    packs_root = default_packs_root()
    manifests = discover(packs_root)
    runner = load_runner(pack_name, cfg, packs_root)
    workspace = tmp_path / "workspace"
    result = seed_workspace(
        ORACLE, workspace, "dks0001", runner, manifests[pack_name],
        timeout_s(cfg), settings={"render_views": False},
    )
    assert result.status == "ok", f"oracle build failed: {result.stop_reason}"

    output = io.StringIO()
    with redirect_stdout(output), redirect_stderr(output):
        exit_code = probe_score_main([str(workspace), str(TRUTH)])
    safe_output = _safe_score_output(output.getvalue())
    assert exit_code == 0, safe_output
    assert "FAIL" not in safe_output, safe_output

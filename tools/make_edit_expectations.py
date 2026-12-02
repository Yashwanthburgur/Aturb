"""Generate the expected values of one single-part edit task from its oracle.

The oracle part of an edit task is the hand-edited reference answer. This tool
builds it through the active pack, measures the exported STEP and writes the
expectation file of the task, so the expectations are never written by hand.

Run as a script:

    uv run python tools/make_edit_expectations.py <task_dir> [--config PATH]

The exit codes are the ones of the core: 0 when the file was written, 1 when
the oracle could not be built or verified, and 2 when the task, the
configuration or the input is wrong.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import tomllib
from pathlib import Path

from aturb.agent.seed import seed_workspace
from aturb.config import ConfigError, active_pack, load_config, timeout_s
from aturb.evals.edit_expect import (
    format_expected_edit_toml,
    measure_expected,
    param_expectations,
)
from aturb.evals.edit_task import EditTask, load_edit_task
from aturb.packs import PackError, default_packs_root, discover, load_runner
from aturb.workspace.io import atomic_write_text

EXPECTED_EDIT_FILE_NAME = "expected_edit.toml"
ORACLE_DIR_NAME = "oracle"


def make_edit_expectations(
    task_dir: Path,
    *,
    config_path: Path | None = None,
) -> Path:
    """Write the expectation file of one edit task and return its path.

    The oracle part is built through the active pack in a temporary folder, the
    exported STEP is measured and the parameter blocks of the seed and of the
    oracle are compared. The file is written only when the build and the
    measurement succeeded, so a broken oracle never leaves a broken expectation
    file behind.
    """
    task = load_edit_task(Path(task_dir))
    oracle_file = _oracle_file(task)
    cfg = load_config(config_path)
    name = active_pack(cfg)
    packs_root = default_packs_root()
    manifests = discover(packs_root)
    if name not in manifests:
        raise PackError(f"unknown pack {name!r}")
    runner = load_runner(name, cfg, packs_root)
    with tempfile.TemporaryDirectory() as temp_dir:
        result = seed_workspace(
            oracle_file, Path(temp_dir), task.part_id, runner, manifests[name],
            timeout_s(cfg))
        if result.status != "ok" or result.step_path is None:
            raise RuntimeError(_build_error(result))
        try:
            measured = measure_expected(result.step_path)
        except Exception as exc:
            raise RuntimeError(
                f"the oracle STEP could not be measured: {exc}") from exc
    changed, unchanged = param_expectations(
        task.seed_part.read_text(encoding="utf-8"),
        oracle_file.read_text(encoding="utf-8"))
    text = format_expected_edit_toml(
        task.part_id, measured, changed, unchanged)
    tomllib.loads(text)
    target = task.task_dir / EXPECTED_EDIT_FILE_NAME
    atomic_write_text(target, text)
    return target


def _oracle_file(task: EditTask) -> Path:
    """Return the oracle part file of one edit task.

    The file with the same name as the starting part is preferred. When it is
    not there, the oracle folder must hold exactly one file.
    """
    oracle_dir = task.task_dir / ORACLE_DIR_NAME
    preferred = oracle_dir / task.seed_part.name
    if preferred.is_file():
        return preferred
    if not oracle_dir.is_dir():
        raise ValueError(f"the oracle/ folder {oracle_dir} does not exist")
    files = sorted(path for path in oracle_dir.iterdir() if path.is_file())
    if len(files) == 1:
        return files[0]
    raise ValueError(
        f"the oracle/ folder {oracle_dir} must hold exactly one part file, "
        f"but it holds {len(files)}")


def _build_error(result) -> str:
    """Return the error text of a failed oracle build."""
    parts = [f"the oracle build failed: {result.error or 'no error text'}"]
    if result.build_status:
        parts.append(f"build status: {result.build_status}")
    if result.failure_kind:
        parts.append(f"failure kind: {result.failure_kind}")
    return "; ".join(parts)


def main(argv: list[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="make_edit_expectations",
        description="Generate the expected values of one edit task.")
    parser.add_argument("task_dir", help="the folder of the edit task")
    parser.add_argument("--config", default=None,
                        help="the configuration file")
    args = parser.parse_args(argv)
    config_path = Path(args.config) if args.config else None
    try:
        written = make_edit_expectations(
            Path(args.task_dir), config_path=config_path)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (ConfigError, PackError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(written)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
